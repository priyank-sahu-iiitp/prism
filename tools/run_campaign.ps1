<#
Campaign driver. One pass, one frozen version, every corpus a table needs.

Phase 1  synthpng only, WSL stopped so the whole host backs the 4,000 MB
         per-worker cap. Parallelism is W concurrent shards of
         hilgert_dataset_eval.py (--shard i/W interleaves scenarios).
         2 shards for the destructive scenarios, 3 elsewhere.
Phase 2  baselines, WSL restarted at 13 GB.

Launch it detached, so closing VS Code cannot take the run with it:

  schtasks /create /tn synthpng_campaign /sc once /st 23:59 /f /tr `
    "powershell -NoProfile -ExecutionPolicy Bypass -File J:\synthpng\01-tool\pngcarver\tools\run_campaign.ps1 -Phase 1"
  schtasks /run /tn synthpng_campaign

The task runs under the Task Scheduler service (parent svchost), not under
the terminal that started it. Verified on this machine.

Progress, from any terminal, with VS Code closed:
  Get-Content J:\synthpng\07-campaign\phase1\*.log -Tail 5
  py J:\synthpng\01-tool\pngcarver\tools\campaign_status.py

  -DryRun prints the commands and runs nothing.
#>
[CmdletBinding()]
param(
    [ValidateSet('1', '2')] [string] $Phase = '1',
    [string] $Out = 'J:\synthpng\07-campaign',
    [switch] $DryRun,
    # Run Phase 2 automatically when Phase 1 finishes, so the whole campaign
    # is one detached launch and nobody has to be at the machine in between.
    [switch] $Chain
)

$ErrorActionPreference = 'Stop'

# Hold the system awake for as long as this driver lives.
#
# Modern Standby does not care that two CPU-bound carvers are running. It
# froze this campaign three times and produced all six of its crashes: the
# parent's 1,020 s subprocess timeout keeps counting while a frozen child
# gets no CPU, so an image needing 130 s is killed and the corpus is
# blocked. Measured windows: 7,267 s overnight (killed extension/34.img),
# 889 s (derived-destructive/35.img) and 2,544 s (four images in
# reference-destructive). The shard clock jumped 7,501 s for one 49-image
# scenario that ended 18 seconds after the machine woke.
#
# This belongs here and not in launch-detached.ps1. The execution state is
# per-thread and dies with the process that set it, and the launcher exits
# the moment it has spawned this script, so a call there would release
# before the first image was carved.
#
# ES_CONTINUOUS (0x80000000) | ES_SYSTEM_REQUIRED (0x00000001) = 2147483649,
# written as a decimal uint32 because PowerShell 5.1 types the hex literal
# as a signed int and -bor then fails. Windows releases it automatically
# when this process exits, so no power setting is changed permanently and
# nothing has to be undone if the driver dies.
if (-not $DryRun) {
    Add-Type -Namespace Win32 -Name Power -MemberDefinition @'
[DllImport("kernel32.dll", SetLastError = true)]
public static extern uint SetThreadExecutionState(uint esFlags);
'@
    $prevState = [Win32.Power]::SetThreadExecutionState([uint32] 2147483649)
    if ($prevState -eq 0) {
        throw ('SetThreadExecutionState failed (Win32 error {0}). The ' +
               'campaign would sleep mid-image and crash, so it is not ' +
               'started.' -f [Runtime.InteropServices.Marshal]::GetLastWin32Error())
    }
}

$PNGC = 'J:\synthpng\01-tool\pngcarver'
$PY   = 'py'
$HARN = Join-Path $PNGC 'tools\hilgert_dataset_eval.py'
$SRCPOOL = 'J:\synthpng\02-datasets\Hilgert_Dataset\png-source-files\png-source-files'
# Five sources, 500 PNGs, of which 471 are large enough to fragment into k
# runs. Its own tool builds the disk images; the path contains a space.
$REALCORPUS = 'J:\synthpng\02-datasets\PNG Corpora'

# Budget: 300 s per image, the pre-registered value (checklist E, section 1
# of PREREGISTRATION.md). One value for every corpus, configuration and
# carver, and never raised for a corpus that times out.
$BUDGET = 300
$MEMCAP = 3000

# name, dataset root, cluster size, shards, extra args
# Order matters only in that the cheap corpora come first, so a problem with
# the harness surfaces in minutes rather than hours.
$PHASE1 = @(
    # Light corpora first, heavy ones last. A crash halts the campaign, so
    # ordering decides how much is usable when one happens: the four light
    # corpora hold about 1,970 images that no image carries near the cap,
    # and they finish in roughly an hour. The heavy corpora are the ones
    # with missing-* scenarios, where images reach 3,000 MB and must be
    # serialised, and they hold almost all of the campaign's runtime.
    @{ Name = 'real-corpus';        Root = $null; Q = 512; W = 2; Extra = @(); Sample = 0; Samplers = @() }  # separate tool, see below
    @{ Name = 'derived-reorder';    Root = 'J:\synthpng\05-real-destructive'; Q = 512; W = 2; Extra = @('--exclude', 'missing'); Sample = 10; Samplers = @('hilgert', 'scalpel3') }
    @{ Name = 'extension';   Root = 'J:\synthpng\02-datasets\Hilgert_Extended'; Q = 512; W = 2; Extra = @(); Sample = 5; Samplers = @('hilgert') }
    @{ Name = 'reference-reorder'; Root = 'J:\synthpng\02-datasets\Hilgert_Dataset'; Q = 512; W = 2; Extra = @('--exclude', 'missing'); Sample = 5; Samplers = @('hilgert', 'scalpel3') }
    # From here on, every corpus has missing-* scenarios.
    @{ Name = 'derived-destructive'; Root = 'J:\synthpng\05-real-destructive'; Q = 512; W = 2; Extra = @('--filter', 'missing'); Sample = 10; Samplers = @('hilgert', 'scalpel3') }
    @{ Name = 'reference-destructive'; Root = 'J:\synthpng\02-datasets\Hilgert_Dataset'; Q = 512; W = 2; Extra = @('--filter', 'missing'); Sample = 5; Samplers = @('hilgert', 'scalpel3') }
    @{ Name = 'chunkcount'; Root = 'J:\synthpng\02-datasets\chunkcount-control'; Q = 512; W = 2; Extra = @('--source-dir', $SRCPOOL); Sample = 0; Samplers = @() }
    @{ Name = 'alloc-512';   Root = 'J:\synthpng\06-blocksize-sweep\cluster_512';   Q = 512;   W = 2; Extra = @(); Sample = 2; Samplers = @('hilgert', 'scalpel3') }
    @{ Name = 'alloc-4096';  Root = 'J:\synthpng\06-blocksize-sweep\cluster_4096';  Q = 4096;  W = 2; Extra = @(); Sample = 2; Samplers = @('hilgert', 'scalpel3') }
    @{ Name = 'alloc-8192';  Root = 'J:\synthpng\06-blocksize-sweep\cluster_8192';  Q = 8192;  W = 2; Extra = @(); Sample = 2; Samplers = @('hilgert', 'scalpel3') }
    @{ Name = 'alloc-16384'; Root = 'J:\synthpng\06-blocksize-sweep\cluster_16384'; Q = 16384; W = 2; Extra = @(); Sample = 2; Samplers = @('hilgert', 'scalpel3') }
    @{ Name = 'alloc-32768'; Root = 'J:\synthpng\06-blocksize-sweep\cluster_32768'; Q = 32768; W = 2; Extra = @(); Sample = 2; Samplers = @('hilgert', 'scalpel3') }
    @{ Name = 'alloc-65536'; Root = 'J:\synthpng\06-blocksize-sweep\cluster_65536'; Q = 65536; W = 2; Extra = @(); Sample = 2; Samplers = @('hilgert', 'scalpel3') }
)

# Tee-Object has no -Encoding in PowerShell 5.1 and always writes UTF-16,
# which made campaign.log and driver.log render as spaced-out characters in
# any plain terminal and in campaign_status.py's output. Write UTF-8 and
# echo the line, which is all Tee-Object was doing here.
function Write-CampaignLog {
    param([string] $Message, [string] $LogPath)
    $Message
    $Message | Out-File -FilePath $LogPath -Append -Encoding utf8
}

# One worker per cap that fits in the memory free right now, reserving
# 2,000 MB for the operating system. Re-read before every corpus rather
# than fixed at launch, so memory released part-way through the campaign
# -- a browser closed, an editor quit -- is picked up by the next corpus
# instead of being wasted for the rest of the run. Floor two, so progress
# never stops; ceiling eight, past which the cores, not the RAM, bind.
function Get-WorkerCount {
    param([int] $CapMb)
    $avail = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1KB)
    $w = [math]::Floor(($avail - 2000) / $CapMb)
    # One, not two, when that is all the memory allows. A floor of two was
    # the cause of every slow image and every timeout crash in this
    # campaign: at 6,563 MB available it started two workers with a
    # combined ceiling of 6,000 MB, both grew, and the host paged. The
    # records show the cost -- 58 per cent of the heavy images' wall time
    # spent stalled rather than computing, and the same scenario taking
    # 9,226 s against 605 s measured with a single worker. Under-committing
    # is 15x faster here than over-committing, so the worst case is one.
    # Pinned at the pre-registered 2. deposit/PREREGISTRATION.md fixes
    # concurrent_workers at 2, and sizing it from free memory was a
    # deviation from that: corpora ran at 1, 2 and 3 workers depending on
    # what the host happened to have free when the corpus started, so
    # per-image cost is not comparable across them. Two workers at a
    # 3,000 MB cap on a 15.8 GB host is what the document fixes and what
    # the host can supply, and the admission floor already holds a worker
    # back when the headroom is briefly not there. The sizing arithmetic
    # above is kept because the measured $avail it reports goes into the
    # log, and because a future campaign may pre-register a different rule.
    $w = 2
    return @($w, $avail)
}

# True when a corpus already holds a finished checkpoint, so a relaunch
# continues from where it stopped instead of recarving work already on disk.
# A crash halts the campaign by design, and without this every restart began
# again at the first corpus: three complete corpora and 1,220 images were
# recarved from scratch each time. A shard counts as finished only when it
# recorded every scenario it was given, so a checkpoint caught mid-write, or
# one from a shard that died inside a scenario, does not qualify.
function Test-CorpusDone {
    param([string] $Dir)
    if (-not (Test-Path $Dir)) { return $false }
    $js = @(Get-ChildItem $Dir -Filter '*shard*.json' -File -ErrorAction SilentlyContinue) +
          @(Get-ChildItem $Dir -Filter 'real_corpus.json' -File -ErrorAction SilentlyContinue)
    if ($js.Count -eq 0) { return $false }
    foreach ($f in $js) {
        try { $d = Get-Content $f.FullName -Raw -ErrorAction Stop | ConvertFrom-Json }
        catch { return $false }
        if ($null -ne $d.scenarios_total -and $d.scenarios_done -ne $d.scenarios_total) {
            return $false
        }
    }
    return $true
}


function Invoke-Corpus {
    param($Spec, [string] $PhaseDir, [string[]] $Tools,
          # 0 carves every image. Above 0 takes the first N of each scenario,
          # which is the stratified sample: deterministic, so it needs no seed
          # and reproduces exactly, unlike a random draw.
          [int] $PerScenario = 0,
          # Keeps a sampled run's records out of the full run's directory.
          [string] $Suffix = '')

    $dir = Join-Path $PhaseDir ($Spec.Name + $Suffix)
    if (-not $DryRun) {
        $null = New-Item -ItemType Directory -Force $dir
        $sized = Get-WorkerCount -CapMb $MEMCAP
        $Spec.W = $sized[0]
        Write-CampaignLog ("[$(Get-Date -Format HH:mm:ss)] $($Spec.Name): " +
            "$($sized[1]) MB free -> $($Spec.W) worker(s) at the $MEMCAP MB cap") `
            (Join-Path $PhaseDir 'campaign.log')
    }
    $jobs = @()
    for ($i = 0; $i -lt $Spec.W; $i++) {
        $argv = @(
            $HARN, $Spec.Root,
            '--tools') + $Tools + @(
            '--blocksize', $Spec.Q,
            '--budget', $BUDGET,
            '--mem-cap-mb', $MEMCAP,
            '--anchor-mode', 'known',
            '--emission', 'runs',
            '--max-runs', '4',
            # Carved output is never discarded.
            '--keep-instance', '-1',
            '--shard', "$i/$($Spec.W)",
            '--work',     (Join-Path $dir "work$i"),
            '--evidence', (Join-Path $dir 'evidence'),
            '--out',      (Join-Path $dir "hilgert_full_shard$i.json")
        ) + $Spec.Extra
        if ($PerScenario -gt 0) {
            $argv += @('--per-scenario', $PerScenario)
        }
        $log = Join-Path $dir "shard$i.log"
        if ($DryRun) {
            "  $PY $($argv -join ' ')  > $log"
            continue
        }
        $jobs += Start-Process -FilePath $PY -ArgumentList $argv `
            -RedirectStandardOutput $log -RedirectStandardError "$log.err" `
            -NoNewWindow -PassThru
    }
    if ($DryRun) { return }

    Write-CampaignLog "[$(Get-Date -Format HH:mm:ss)] $($Spec.Name): $($Spec.W) shard(s) started" (Join-Path $PhaseDir 'campaign.log')
    $jobs | Wait-Process
    $bad = @($jobs | Where-Object { $_.ExitCode -ne 0 })
    $msg = "[$(Get-Date -Format HH:mm:ss)] $($Spec.Name): done, exit codes $(($jobs | ForEach-Object { $_.ExitCode }) -join ',')"
    Write-CampaignLog $msg (Join-Path $PhaseDir 'campaign.log')
    if ($bad) {
        # A non-zero exit is a crash, a blocked result or a missing source
        # pool. The checklist says a crash blocks the results, so stop here
        # rather than carrying on and building tables over a hole.
        Write-CampaignLog "RESULTS BLOCKED: $($Spec.Name) had $($bad.Count) shard(s) exit non-zero. See $dir" (Join-Path $PhaseDir 'campaign.log')
        throw "campaign halted at $($Spec.Name)"
    }
}

if ($Phase -eq '1') {
    $phaseDir = Join-Path $Out 'phase1'
    if (-not $DryRun) { $null = New-Item -ItemType Directory -Force $phaseDir }
    'Stopping WSL so the whole host backs the per-worker cap.'
    if (-not $DryRun) {
        wsl.exe --shutdown
        Start-Sleep -Seconds 5
        # Two workers at the cap, plus headroom for the OS, is the floor.
        # This waits rather than failing: the launch is detached, and the
        # operator closes VS Code after it starts, so the gate is normally
        # short by roughly the size of the editor at the moment of launch.
        # One worker's cap plus headroom, not two. The worker count is now
        # sized from free memory and may legitimately be one, so demanding
        # two workers' worth here blocked the run at 6,500 MB when a single
        # worker needed only 3,500 and would have carved happily. Get-WorkerCount
        # decides how many actually start once this clears.
        $need = $MEMCAP + 500
        $waited = 0
        while ($true) {
            $avail = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1KB)
            if ($avail -ge $need) { break }
            if ($waited -eq 0) {
                "Waiting for memory: $avail MB available, $need MB needed " +
                "for one worker at the $MEMCAP MB cap. Close VS Code and the " +
                "browsers. This waits; it does not fail."
            }
            elseif ($waited % 300 -eq 0) {
                "  still waiting: $avail MB available after $waited s"
            }
            Start-Sleep -Seconds 15
            $waited += 15
        }
        "Windows available: $avail MB; gate of $need MB met after $waited s."

        # Size the worker count from the memory that is actually free, once,
        # at launch, and use it for every corpus. Measured: of 1,809 image
        # records, 1,801 peak under 250 MiB and account for a quarter of the
        # carve time, while the handful over 250 MiB need the full 3,000 MB
        # cap and account for three quarters of it. Threads cannot divide
        # those: the search is pure Python and CPU-bound, 168 s of CPU in
        # 171 s of wall on the worst image measured. Only whole processes
        # help, and only as many as the cap fits in RAM. Reserving 2,000 MB
        # for the operating system, each further 3,000 MB buys one more
        # concurrent heavy carve, so this is where the campaign's runtime is
        # decided. The MEM_FLOOR_MB guard then throttles admission inside
        # the run if the host gets tighter than the launch figure.
        $sized = Get-WorkerCount -CapMb $MEMCAP
        "Workers at launch: $($sized[0]), from $avail MB available at the " +
        "$MEMCAP MB cap. Each corpus re-reads free memory before it starts, " +
        "so memory freed during the run is used by the corpora still to come."
    }
    foreach ($spec in $PHASE1) {
        $doneDir = Join-Path $phaseDir $spec.Name
        if ((-not $DryRun) -and (Test-CorpusDone $doneDir)) {
            Write-CampaignLog ("[$(Get-Date -Format HH:mm:ss)] $($spec.Name): " +
                "already complete, skipping") (Join-Path $phaseDir 'campaign.log')
            continue
        }
        if ($null -eq $spec.Root) {
            # The real corpus builds its own disk images from source PNGs, so
            # it has its own tool rather than a dataset root. It used to print
            # "SKIPPED here" on a real run, with a command that omitted the
            # tool's required corpus argument, no memory cap and no evidence
            # output: the corpus behind tab:realsource was not carved by the
            # campaign at all. It now runs under the same budget, the same
            # cap and the same per-output records as every other corpus.
            $d = Join-Path $phaseDir 'real-corpus'
            $cmd = ("$PY $PNGC\tools\real_corpus_tool_comparison.py " +
                    "`"$REALCORPUS`" --block 512 --budget $BUDGET " +
                    "--mem-cap-mb $MEMCAP --keep-instance -1 " +
                    "--tools synthpng --work `"$d\work`" " +
                    "--evidence `"$d\evidence`" --out `"$d\real_corpus.json`"")
            if ($DryRun) { "  $cmd" }
            else {
                $null = New-Item -ItemType Directory -Force $d
                Invoke-Expression "$cmd > `"$d\real-corpus.log`" 2>&1"
                if ($LASTEXITCODE -ne 0) {
                    throw ("real corpus exited $LASTEXITCODE; see " +
                           "$d\real-corpus.log. Campaign halted rather than " +
                           "carrying on with a corpus missing.")
                }
            }
            continue
        }
        Invoke-Corpus -Spec $spec -PhaseDir $phaseDir -Tools @('synthpng')
    }
    'Phase 1 complete.'
    if ($Chain) {
        'Chaining to Phase 2.'
        if ($DryRun) {
            & $PSCommandPath -Phase 2 -Out $Out -DryRun
        } else {
            & $PSCommandPath -Phase 2 -Out $Out
        }
        'Phase 2 complete; campaign finished.'
    }
}
else {
    $phaseDir = Join-Path $Out 'phase2'
    if (-not $DryRun) { $null = New-Item -ItemType Directory -Force $phaseDir }
    'Starting WSL at 13 GB for the baselines.'
    if (-not $DryRun) { wsl.exe -e true }
    # foremost, scalpel and photorec run in full: their archived per-output
    # hashes cover too little to verify a sample against. hilgert and
    # scalpel3 take the stratified sample and are driven separately, because
    # the sample is a list of images rather than whole scenarios.
    foreach ($spec in $PHASE1) {
        if ($null -eq $spec.Root) { continue }
        if ($spec.Name -notlike 'reference*') { continue }
        Invoke-Corpus -Spec $spec -PhaseDir $phaseDir `
            -Tools @('foremost', 'scalpel', 'photorec')
    }
    # The stratified sample. These used to be left to a separate run, which
    # meant a chained campaign produced no hilgert or scalpel3 rows at all:
    # 572 images behind tab:headline, tab:strata, tab:chunkslice, tab:destreal
    # and tab:sweep. Each corpus takes the first N of every scenario, N being
    # 10 per cent of that scenario's images, which reproduces
    # estimate_campaign.py exactly: hilgert 332, scalpel3 240.
    foreach ($spec in $PHASE1) {
        if ($null -eq $spec.Root) { continue }
        if ($spec.Sample -le 0 -or $spec.Samplers.Count -eq 0) { continue }
        Invoke-Corpus -Spec $spec -PhaseDir $phaseDir `
            -Tools $spec.Samplers -PerScenario $spec.Sample -Suffix '-sample'
    }

    # The real corpus takes its sample by source rather than by scenario.
    $rd = Join-Path $phaseDir 'real-corpus-sample'
    $rcmd = ("$PY $PNGC\tools\real_corpus_tool_comparison.py " +
             "`"$REALCORPUS`" --block 512 --budget $BUDGET " +
             "--mem-cap-mb $MEMCAP --keep-instance -1 --per-source 10 " +
             "--tools hilgert --work `"$rd\work`" " +
             "--evidence `"$rd\evidence`" --out `"$rd\real_corpus.json`"")
    if ($DryRun) { "  $rcmd" }
    else {
        $null = New-Item -ItemType Directory -Force $rd
        Invoke-Expression "$rcmd > `"$rd\real-corpus-sample.log`" 2>&1"
        if ($LASTEXITCODE -ne 0) {
            throw "real corpus baseline exited $LASTEXITCODE; see $rd"
        }
    }

    'Phase 2 complete: full baselines and the stratified sample.'
}
