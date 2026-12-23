param(
    [Parameter(Mandatory=$true)][string]$InputJson,
    [Parameter(Mandatory=$true)][string]$OutputJson
)
$ErrorActionPreference = "Stop"

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) {
    $lang = [Windows.Globalization.Language]::new("en-US")
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
}
if ($null -eq $engine) {
    throw "No Windows OCR language pack available."
}

$paths = Get-Content -Raw -Encoding UTF8 $InputJson | ConvertFrom-Json
$results = @()

foreach ($imgPath in $paths) {
    $absPath = [System.IO.Path]::GetFullPath($imgPath)
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($absPath)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $ocrRes = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

    $linesOut = @()
    foreach ($line in $ocrRes.Lines) {
        $wordsOut = @()
        $minX = [double]::PositiveInfinity
        $minY = [double]::PositiveInfinity
        $maxX = 0.0
        $maxY = 0.0
        foreach ($w in $line.Words) {
            $r = $w.BoundingRect
            if ($r.X -lt $minX) { $minX = $r.X }
            if ($r.Y -lt $minY) { $minY = $r.Y }
            if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
            if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
            $wordsOut += [ordered]@{
                text = $w.Text
                x = [math]::Round($r.X, 1)
                y = [math]::Round($r.Y, 1)
                w = [math]::Round($r.Width, 1)
                h = [math]::Round($r.Height, 1)
            }
        }
        $linesOut += [ordered]@{
            text = $line.Text
            x0 = if ($wordsOut.Count -gt 0) { [math]::Round($minX, 1) } else { 0 }
            y0 = if ($wordsOut.Count -gt 0) { [math]::Round($minY, 1) } else { 0 }
            x1 = [math]::Round($maxX, 1)
            y1 = [math]::Round($maxY, 1)
            words = $wordsOut
        }
    }

    $stream.Dispose()
    $results += [ordered]@{
        image = $imgPath
        width = $bitmap.PixelWidth
        height = $bitmap.PixelHeight
        lines = $linesOut
    }
}

$results | ConvertTo-Json -Depth 6 | Set-Content -Encoding UTF8 $OutputJson
