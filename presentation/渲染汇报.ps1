param(
    [string]$Deck = (Join-Path $PSScriptRoot '项目汇报-评审修订版.pptx'),
    [string]$Preview = (Join-Path $PSScriptRoot 'preview-评审修订版'),
    [switch]$SkipPdf
)
$ErrorActionPreference = 'Stop'
$deckPath = (Resolve-Path -LiteralPath $Deck).Path
$previewPath = (New-Item -ItemType Directory -Force -Path $Preview).FullName
$app = New-Object -ComObject PowerPoint.Application
$presentation = $null
try {
    $presentation = $app.Presentations.Open($deckPath, -1, 0, 0)
    if ($presentation.PageSetup.SlideWidth * 9 -ne $presentation.PageSetup.SlideHeight * 16) {
        throw '幻灯片比例与 16:9 不符。'
    }
    foreach ($slide in $presentation.Slides) {
        $file = Join-Path $previewPath ('slide-{0:D2}.png' -f $slide.SlideIndex)
        $slide.Export($file, 'PNG', 1600, 900)
        foreach ($shape in $slide.Shapes) {
            if ($shape.HasTextFrame -eq -1 -and $shape.TextFrame2.HasText -eq -1) {
                $range = $shape.TextFrame2.TextRange
                if ($range.BoundWidth -gt ($shape.Width + 1) -or $range.BoundHeight -gt ($shape.Height + 1)) {
                    Write-Warning ('第 {0} 页文字超出文本框 {1} ({2:F0} x {3:F0} / {4:F0} x {5:F0})' -f $slide.SlideIndex, $range.Text, $range.BoundWidth, $range.BoundHeight, $shape.Width, $shape.Height)
                }
            }
        }
    }
    if (-not $SkipPdf) {
        $pdf = [System.IO.Path]::ChangeExtension($deckPath, '.pdf')
        $presentation.SaveAs($pdf, 32)
    }
    Write-Output ('PowerPoint 已渲染 {0} 页。' -f $presentation.Slides.Count)
} finally {
    if ($null -ne $presentation) { $presentation.Close() }
    if ($app.Presentations.Count -eq 0) { $app.Quit() }
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($app)
}
