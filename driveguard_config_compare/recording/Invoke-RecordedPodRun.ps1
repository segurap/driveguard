<# Run from Windows PowerShell. Requires a passphrase-unlocked key in an SSH agent.
   Uploads recording helpers by default. Does not start/stop Pods, install tools,
   update the runner checkout, or delete remote evidence. #>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$SshTarget,
    [string]$KeyPath = "$env:USERPROFILE\.ssh\driveguard_runpod",
    [string]$RemoteRepo = '/home/dev/driveguard_ws/src/driveguard',
    [string]$RemoteWorkspace = '/home/dev/driveguard_ws',
    [string]$RemoteSupervisor = '',
    [string]$RemoteRecorder = '',
    [string]$LocalRecorder = '',
    [string]$Scenario = '',
    [ValidateSet('autoware-a', 'autoware-b')][string]$StackConfig = 'autoware-a',
    [switch]$WindowVideo,
    [ValidatePattern('^[A-Za-z0-9_. -]+$')][string]$WindowTitle = 'AWSIM',
    [ValidateRange(1, 60)][int]$WindowFps = 10,
    [ValidateRange(0, 51)][int]$WindowCrf = 26,
    [ValidateRange(0, 8192)][int]$WindowWidth = 0,
    [switch]$RosBag,
    [string[]]$BagTopic = @(),
    [ValidateSet('none', 'zstd')][string]$BagCompression = 'none',
    [switch]$TrimVideo,
    [ValidateRange(0, 3600)][int]$ClipBeforeSeconds = 5,
    [ValidateRange(0, 3600)][int]$ClipAfterSeconds = 5,
    [ValidateRange(0, 51)][int]$ClipCrf = 26,
    [ValidateRange(-1, 86400)][int]$CameraClipStartSeconds = -1,
    [ValidateRange(-1, 86400)][int]$CameraClipEndSeconds = -1,
    [string]$OutputRoot = '/workspace/driveguard-results',
    [string]$BackupRoot = "$env:USERPROFILE\OneDrive\Documents\DriveGuard-backups",
    [ValidateRange(60, 86400)][int]$RunTimeoutSeconds = 5400,
    [ValidateRange(1, 1440)][int]$WaitMinutes = 100,
    [string]$RunId = ('recorded-' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')),
    [switch]$DownloadOnly
)
$ErrorActionPreference = 'Stop'
if (-not $LocalRecorder) {
    $LocalRecorder = Join-Path $PSScriptRoot '..\..\..\driveguard-env\scripts\record_ros_camera.py'
}
if ($SshTarget -notmatch '^[A-Za-z0-9._-]+@[A-Za-z0-9.-]+$') { throw 'Invalid SSH target' }
if ($RunId -notmatch '^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$') { throw 'Invalid run ID' }
if (($CameraClipStartSeconds -eq -1) -ne ($CameraClipEndSeconds -eq -1)) { throw 'Supply both verified camera offsets' }
if ($CameraClipStartSeconds -ge 0 -and (-not $TrimVideo -or $CameraClipEndSeconds -le $CameraClipStartSeconds)) { throw 'Camera offsets require -TrimVideo and an increasing range' }
if ($WindowWidth -eq 2 -or $WindowWidth % 2) { throw 'WindowWidth must be 0 or an even width of at least 4' }
if (($BagTopic.Count -or $BagCompression -ne 'none') -and -not $RosBag) { throw 'Bag options require -RosBag' }
foreach ($topic in $BagTopic) {
    if ($topic -notmatch '^/[A-Za-z0-9_/]+$') { throw 'Invalid bag topic' }
}
$recordingOptions = ''
if ($WindowVideo) {
    $recordingOptions += " --window-video --window-title '$WindowTitle' --window-fps $WindowFps --window-crf $WindowCrf --window-width $WindowWidth"
}
if ($RosBag) {
    $recordingOptions += " --rosbag --bag-compression $BagCompression"
    foreach ($topic in $BagTopic) { $recordingOptions += " --bag-topic '$topic'" }
}
$stageSupervisor = -not $RemoteSupervisor
$stageRecorder = -not $RemoteRecorder
$toolsDirectory = "$OutputRoot/.recording-tools/$RunId"
if ($stageSupervisor) { $RemoteSupervisor = "$toolsDirectory/recorded_run.py" }
if ($stageRecorder) { $RemoteRecorder = "$toolsDirectory/record_ros_camera.py" }
if (-not $Scenario) {
    $Scenario = "$RemoteRepo/driveguard_scenario_runner/scenarios/shinjuku_spawn_to_lanelet136.yaml"
}
foreach ($path in @($RemoteRepo, $RemoteWorkspace, $RemoteSupervisor, $RemoteRecorder, $Scenario, $OutputRoot)) {
    if ($path -notmatch '^/[A-Za-z0-9_./-]+$') { throw "Unsupported remote path: $path" }
}
if (-not (Test-Path -LiteralPath $KeyPath -PathType Leaf)) { throw 'SSH key file not found' }
$sshOptions = @('-tt', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
    '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=2',
    '-o', 'StrictHostKeyChecking=yes', '-i', $KeyPath)

function Invoke-Pod([string]$Command) {
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Command.Replace("`r`n", "`n")))
    $marker = 'DG_' + [Guid]::NewGuid().ToString('N')
    # Short heredoc lines avoid the PTY's canonical-input line-size limit when
    # staging scripts. Suppress prompts/echo before framing the response.
    $payloadLines = for ($i = 0; $i -lt $encoded.Length; $i += 76) {
        $encoded.Substring($i, [Math]::Min(76, $encoded.Length - $i))
    }
    $request = @(
        'stty -echo; PS1=; PS2=; bind ''set enable-bracketed-paste off'' 2>/dev/null || true',
        'DG_TMP=$(mktemp) || exit 2; trap ''rm -f "$DG_TMP"'' EXIT',
        ("base64 -d <<'${marker}_PAYLOAD' | bash >" + '"$DG_TMP" 2>&1'),
        ($payloadLines -join "`n"),
        "${marker}_PAYLOAD",
        # Emit one compound response without an interactive prompt between its
        # markers/body. Base64 keeps JSON and chunk output independent of PTY
        # line wrapping, bracketed-paste escapes, and terminal CR conversion.
        ('rc=$?; ' + "printf '\n${marker}_BEGIN\n'; " + 'base64 < "$DG_TMP"; ' +
         "printf '\n${marker}_RC=%s\n${marker}_END\n' " + '"$rc"; rm -f "$DG_TMP"')
    ) -join "`n"
    # Windows PowerShell 5.1 wraps native stderr as ErrorRecords. A normal SSH
    # closure message must not abort before exit-code/response validation.
    $previousPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $lines = @($request, 'exit', '') | & ssh @sshOptions $SshTarget 2>&1
        $sshExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    $text = (($lines | ForEach-Object { $_.ToString() }) -join "`n").Replace("`r", '')
    $match = [regex]::Match($text, "(?ms)^${marker}_BEGIN\n(?<body>.*?)\n${marker}_RC=(?<rc>\d+)\n${marker}_END")
    if ($sshExit -ne 0 -or -not $match.Success) {
        throw "SSH failed/incomplete. Unlock your key in an SSH agent and verify access. Do not relaunch blindly; inspect run $RunId."
    }
    try {
        $body = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($match.Groups['body'].Value))
    } catch {
        throw "Corrupt SSH response payload. Inspect existing run $RunId; do not launch a duplicate."
    }
    if ([int]$match.Groups['rc'].Value -ne 0) { throw $body }
    return $body.Trim()
}

$remote = "$OutputRoot/$RunId"
$session = "dg-$RunId"
if (-not $DownloadOnly) {
    $stage = "mkdir -p '$OutputRoot/.recording-tools'`nmkdir '$toolsDirectory'`n"
    foreach ($tool in @(
        @{ upload=$stageSupervisor; local="$PSScriptRoot\recorded_run.py"; remote=$RemoteSupervisor },
        @{ upload=$stageRecorder; local=$LocalRecorder; remote=$RemoteRecorder }
    )) {
        if ($tool.upload) {
            $contents = [IO.File]::ReadAllText((Resolve-Path -LiteralPath $tool.local).Path).Replace("`r`n", "`n")
            $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($contents))
            $stage += "printf %s '$encoded' | base64 -d > '$($tool.remote)'`n"
        }
    }
    # Deliberately refuse an existing ID. Recovery uses -DownloadOnly, never another launch.
    $start = @'
set -e
test ! -e '__REMOTE__'
command -v tmux >/dev/null
command -v python3 >/dev/null
command -v tar >/dev/null
command -v sha256sum >/dev/null
test -d '__ROOT__' && test -w '__ROOT__'
if tmux has-session -t '=__SESSION__' 2>/dev/null; then
  echo 'Run session already exists'; exit 2
fi
__STAGE__
test -r '__SUPERVISOR__'
tmux new-session -d -s '__SESSION__' "python3 '__SUPERVISOR__' --repo '__REPO__' --workspace '__WORKSPACE__' --recorder '__RECORDER__' --scenario '__SCENARIO__' --stack-config '__STACK__' --output-root '__ROOT__' --run-id '__RUNID__' --timeout __TIMEOUT__ __RECORDING__ > '__ROOT__/__RUNID__.supervisor.log' 2>&1"
echo 'Submitted __RUNID__; Pod remains running and billing.'
'@
    $replacements = @{
        '__SUPERVISOR__'=$RemoteSupervisor; '__REMOTE__'=$remote; '__ROOT__'=$OutputRoot;
        '__SESSION__'=$session; '__REPO__'=$RemoteRepo; '__WORKSPACE__'=$RemoteWorkspace;
        '__RECORDER__'=$RemoteRecorder; '__SCENARIO__'=$Scenario; '__STACK__'=$StackConfig;
        '__RUNID__'=$RunId; '__TIMEOUT__'=[string]$RunTimeoutSeconds; '__STAGE__'=$stage;
        '__RECORDING__'=$recordingOptions
    }
    foreach ($item in $replacements.GetEnumerator()) { $start = $start.Replace($item.Key, $item.Value) }
    Write-Host (Invoke-Pod $start)
}

$deadline = [DateTime]::UtcNow.AddMinutes($WaitMinutes)
do {
    $state = Invoke-Pod @"
if test -f '$remote/status.json'; then
  cat '$remote/status.json'
elif tmux has-session -t '=$session' 2>/dev/null; then
  printf '{"state":"starting"}\n'
else
  echo 'Supervisor did not start or crashed before writing status. Inspect $OutputRoot/$RunId.supervisor.log'; exit 2
fi
"@ | ConvertFrom-Json
    Write-Host "Run $RunId : $($state.state)"
    if ($state.state -in @('complete', 'failed')) { break }
    if ([DateTime]::UtcNow -gt $deadline) {
        throw "Local wait expired; remote run may continue. Recover using -DownloadOnly -RunId $RunId."
    }
    Start-Sleep -Seconds 15
} while ($true)

# Status is written only after runner/recorder cleanup, so the run is stable to archive.
$remoteArchive = "$remote.tar.gz"
$exportName = ''
$prepareArchive = @"
  tar --exclude='$RunId/clips' -czf "`$archive.tmp" -C '$OutputRoot' '$RunId' '$RunId.supervisor.log'
  mv "`$archive.tmp" "`$archive"
"@
if ($TrimVideo) {
    $exportName = "pre$ClipBeforeSeconds-post$ClipAfterSeconds-crf$ClipCrf"
    $manualOffsets = ''
    if ($CameraClipStartSeconds -ge 0) {
        $exportName += "-camera$CameraClipStartSeconds-$CameraClipEndSeconds"
        $manualOffsets = " --camera-start-seconds $CameraClipStartSeconds --camera-end-seconds $CameraClipEndSeconds"
    }
    $remoteArchive = "$remote.clips-$exportName.tar.gz"
    $clipSource = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'clip_recording.py')).Replace("`r`n", "`n")
    $clipBytes = [Text.Encoding]::UTF8.GetBytes($clipSource)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $helperHash = ([BitConverter]::ToString($sha.ComputeHash($clipBytes))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose() }
    $helper = "$OutputRoot/.recording-tools/exports/clip-$helperHash.py"
    $encodedHelper = [Convert]::ToBase64String($clipBytes)
    $prepareArchive = @"
  mkdir -p '$OutputRoot/.recording-tools/exports'
  if ! test -f '$helper'; then
    printf %s '$encodedHelper' | base64 -d > '$helper.tmp'
    mv '$helper.tmp' '$helper'
  fi
  python3 '$helper' '$remote' --before $ClipBeforeSeconds --after $ClipAfterSeconds --crf $ClipCrf $manualOffsets >/dev/null
"@
}
$metadata = Invoke-Pod @"
set -e
archive='$remoteArchive'
if ! test -f "`$archive"; then
$prepareArchive
fi
stat -c %s "`$archive"
sha256sum "`$archive" | cut -d ' ' -f 1
"@
$fields = $metadata -split '\s+'
if ($fields.Count -ne 2 -or $fields[1] -notmatch '^[a-f0-9]{64}$') { throw 'Invalid archive metadata' }
$total = [long]$fields[0]
$expectedHash = $fields[1]
$clipDetails = $null
if ($TrimVideo) {
    $clipDetails = Invoke-Pod "cat '$remote/clips/$exportName/manifest.json'" | ConvertFrom-Json
    foreach ($omitted in $clipDetails.omitted_videos.PSObject.Properties) {
        Write-Warning "Compact archive omits $($omitted.Name): $($omitted.Value). Original remains on Pod."
    }
}
$local = Join-Path $BackupRoot $RunId
if ($TrimVideo) { $local = Join-Path $local "clips-$exportName" }
New-Item -ItemType Directory -Path $local -Force | Out-Null
$archive = Join-Path $local 'recording-bundle.tar.gz'
$partial = "$archive.part"
if (Test-Path -LiteralPath $archive) {
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expectedHash) {
        throw 'Existing local archive does not match remote. Preserve it and choose another BackupRoot.'
    }
} else {
    $stream = [IO.File]::Open($partial, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::Write)
    try {
        if ($stream.Length -gt $total) { throw 'Partial download is larger than remote archive' }
        $offset = $stream.Seek(0, [IO.SeekOrigin]::End)
        while ($offset -lt $total) {
            $length = [Math]::Min([long]1048576, $total - $offset)
            # Retry only this read-only chunk, never submission or export commands.
            # Do not append anything until both response decoding and length pass.
            for ($attempt = 1; $attempt -le 3; $attempt++) {
                try {
                    $payload = Invoke-Pod @"
set -o pipefail
dd if='$remoteArchive' bs=1048576 skip=$offset count=$length iflag=skip_bytes,count_bytes status=none | base64
"@
                    $bytes = [Convert]::FromBase64String($payload)
                    if ($bytes.Length -ne $length) { throw "Incomplete chunk at byte $offset" }
                    break
                } catch {
                    if ($attempt -eq 3) {
                        throw "Download failed at byte ${offset}: $($_.Exception.Message) Partial retained at $partial. Resume with -DownloadOnly -RunId $RunId and the same download options."
                    }
                    Write-Warning "Chunk at byte $offset failed (attempt $attempt/3): $($_.Exception.Message) Retrying the same bytes."
                    Start-Sleep -Seconds 2
                }
            }
            $stream.Write($bytes, 0, $bytes.Length)
            $offset += $bytes.Length
            Write-Host "Downloaded $offset / $total bytes"
        }
    } finally { $stream.Dispose() }
    if ((Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expectedHash) {
        throw "Checksum mismatch. Partial retained at $partial; preserve or rename it before retrying."
    }
    Move-Item -LiteralPath $partial -Destination $archive
}
@{ remote=$remote; remote_archive=$remoteArchive; trimmed=[bool]$TrimVideo; clip_details=$clipDetails; bytes=$total; sha256=$expectedHash; status=$state } |
    ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $local 'download-manifest.json') -Encoding UTF8
Write-Host "Verified archive: $archive"
Write-Host 'Archive retained without automatic extraction. Pod remains running and billing.'
if ($state.state -eq 'failed') { throw "Run failed; evidence downloaded. $($state.error)" }
