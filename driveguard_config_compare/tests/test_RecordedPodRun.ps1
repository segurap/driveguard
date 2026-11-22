# Offline protocol/transfer tests. Replaces ssh with a fixture; never connects.
$ErrorActionPreference = 'Stop'
$testRoot = Join-Path ([IO.Path]::GetTempPath()) ('dg-recorded-test-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testRoot | Out-Null
$key = Join-Path $testRoot 'fixture-key'
[IO.File]::WriteAllText($key, 'not a real private key')
$global:dgTestRequests = [Collections.Generic.List[string]]::new()
$global:dgTestDownloadOffsets = [Collections.Generic.List[long]]::new()
$global:dgTestExit = 0
$global:dgTestCorruptChunks = 0
function global:ssh {
    $raw = @($input) -join "`n"
    $match = [regex]::Match($raw, "(?s)base64 -d <<'(?<marker>DG_[a-f0-9]+)_PAYLOAD' \| bash[^\n]*\n(?<payload>.*?)\n\k<marker>_PAYLOAD")
    if (-not $match.Success) { throw 'Bad SSH framing' }
    foreach ($line in ($match.Groups['payload'].Value -split "`n")) {
        if ($line.Length -gt 76) { throw 'PTY input line too long' }
    }
    $command = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($match.Groups['payload'].Value))
    $global:dgTestRequests.Add($command)
    if ($command.Contains('tmux new-session')) { $body = 'Submitted fixture' }
    elseif ($command.Contains('status.json')) { $body = '{"state":"complete","runner_exit":0}' }
    elseif ($command.Contains('/manifest.json')) { $body = '{"omitted_videos":{}}' }
    elseif ($command.Contains('stat -c')) {
        $body = "3`nba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    } elseif ($command.Contains('dd if=')) {
        $offsetMatch = [regex]::Match($command, 'skip=(\d+) count=(\d+)')
        if (-not $offsetMatch.Success) { throw 'Missing byte offset' }
        $offset = [int]$offsetMatch.Groups[1].Value
        $global:dgTestDownloadOffsets.Add($offset)
        $body = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes('abc'.Substring($offset)))
    } else { throw 'Unexpected remote command' }
    $marker = $match.Groups['marker'].Value
    $global:LASTEXITCODE = $global:dgTestExit
    $wireBody = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($body))
    if ($command.Contains('dd if=') -and $global:dgTestCorruptChunks -gt 0) {
        $global:dgTestCorruptChunks--
        $wireBody = '!corrupt!'
    }
    # Real PTYs insert controls outside the payload; decoded JSON remains exact.
    "$([char]27)[?2004l`n${marker}_BEGIN`n$wireBody`n${marker}_RC=0`n${marker}_END`n$([char]27)[?2004h"
    # Regression: like native SSH, emit stderr even when the command succeeded.
    # This inherits the caller's preference and would terminate the old wrapper.
    Write-Error 'Connection to ssh.runpod.io closed.'
}
try {
    $wrapper = Join-Path $PSScriptRoot '../recording/Invoke-RecordedPodRun.ps1'
    & $wrapper -SshTarget fixture@example.invalid -KeyPath $key -BackupRoot $testRoot -RunId download -DownloadOnly
    if (@($global:dgTestRequests | Where-Object { $_.Contains('tmux new-session') }).Count) {
        throw 'DownloadOnly launched a run'
    }
    if ([IO.File]::ReadAllText((Join-Path $testRoot 'download/recording-bundle.tar.gz')) -ne 'abc') {
        throw 'Downloaded bytes differ'
    }
    $global:dgTestExit = 1
    $rejected = $false
    try {
        & $wrapper -SshTarget fixture@example.invalid -KeyPath $key -BackupRoot $testRoot -RunId download -DownloadOnly
    } catch {
        if ($_.Exception.Message -notmatch 'SSH failed/incomplete') { throw }
        $rejected = $true
    } finally { $global:dgTestExit = 0 }
    if (-not $rejected) { throw 'Nonzero SSH exit was accepted' }
    $global:dgTestRequests.Clear()
    # Supply a fixture recorder to test staging without requiring the env repo.
    & $wrapper -SshTarget fixture@example.invalid -KeyPath $key -BackupRoot $testRoot -RunId start -LocalRecorder $key -WindowVideo -WindowCrf 28 -WindowWidth 1280 -RosBag -BagCompression zstd -BagTopic '/clock','/api/routing/state'
    if (@($global:dgTestRequests | Where-Object { $_.Contains('tmux new-session') }).Count -ne 1) {
        throw 'Expected exactly one run submission'
    }
    $submission = @($global:dgTestRequests | Where-Object { $_.Contains('tmux new-session') })[0]
    foreach ($option in @('--window-video', '--window-crf 28', '--window-width 1280', '--rosbag', '--bag-compression zstd', "--bag-topic '/clock'", "--bag-topic '/api/routing/state'")) {
        if (-not $submission.Contains($option)) { throw "Missing forwarded recording option: $option" }
    }
    $resume = Join-Path $testRoot 'resume'
    New-Item -ItemType Directory $resume | Out-Null
    [IO.File]::WriteAllText((Join-Path $resume 'recording-bundle.tar.gz.part'), 'a')
    $global:dgTestCorruptChunks = 1
    & $wrapper -SshTarget fixture@example.invalid -KeyPath $key -BackupRoot $testRoot -RunId resume -DownloadOnly
    if ($global:dgTestDownloadOffsets[-1] -ne 1) { throw 'Partial transfer did not resume from its byte offset' }
    if ($global:dgTestDownloadOffsets[-2] -ne 1 -or $global:dgTestCorruptChunks -ne 0) { throw 'Corrupt chunk was not retried at the same offset' }
    $global:dgTestRequests.Clear()
    & $wrapper -SshTarget fixture@example.invalid -KeyPath $key -BackupRoot $testRoot -RunId download -DownloadOnly -TrimVideo
    if (@($global:dgTestRequests | Where-Object { $_.Contains('tmux new-session') }).Count) { throw 'Clip recovery launched a scenario' }
    $clipManifest = Get-Content (Join-Path $testRoot 'download/clips-pre5-post5-crf26/download-manifest.json') -Raw | ConvertFrom-Json
    if (-not $clipManifest.trimmed -or $clipManifest.remote_archive -notlike '*.clips-pre5-post5-crf26.tar.gz') { throw 'Clip export selected the wrong archive' }
    $metadataRequest = @($global:dgTestRequests | Where-Object { $_.Contains('stat -c') })[0]
    if (-not $metadataRequest.Contains('--before 5 --after 5 --crf 26')) { throw 'Clip margins not forwarded' }
    if (-not (Test-Path (Join-Path $testRoot 'download/recording-bundle.tar.gz'))) { throw 'Original full archive was overwritten' }
    $global:dgTestRequests.Clear()
    & $wrapper -SshTarget fixture@example.invalid -KeyPath $key -BackupRoot $testRoot -RunId legacy -DownloadOnly -TrimVideo -CameraClipStartSeconds 120 -CameraClipEndSeconds 300
    $manualRequest = @($global:dgTestRequests | Where-Object { $_.Contains('stat -c') })[0]
    if (-not $manualRequest.Contains('--camera-start-seconds 120 --camera-end-seconds 300')) { throw 'Legacy camera offsets were not forwarded' }
    if (-not (Test-Path (Join-Path $testRoot 'legacy/clips-pre5-post5-crf26-camera120-300/recording-bundle.tar.gz'))) { throw 'Manual offsets did not get a separate archive path' }
    Write-Host 'PASS: SSH stderr handling/nonzero rejection, framing, helper staging, single launch, recovery, resume, and checksum.'
    Write-Host "Fixture artifacts: $testRoot"
} finally {
    Remove-Item Function:\ssh
    Remove-Variable dgTestRequests, dgTestDownloadOffsets, dgTestExit, dgTestCorruptChunks -Scope Global
}
