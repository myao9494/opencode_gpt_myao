# onenote_export.ps1 - Export OneNote pages for the onenote-cache skill (run with 32-bit Windows PowerShell).
#
# Spec (this file must stay ASCII only: Windows PowerShell 5.1 reads BOM-less files in the ANSI code page):
# - Opens OneNote through COM (OneNote.Application). Needs the OneNote desktop app (Microsoft 365 / Office).
# - Writes into -OutDir:
#     hierarchy.xml   GetHierarchy("", hsPages): notebooks, section groups, sections, pages (id, name, lastModifiedTime)
#     pages\NNNNN.xml GetPageContent(id, piBasic) for new or changed pages only (differential export)
#     exported.tsv    page_id <TAB> relative file <TAB> ok|error <TAB> message <TAB> link (GetHyperlinkToObject, empty if unavailable)
#     result.json     {"ok": true|false, "error_code": "...", "message": "...", "pages_total": n, "exported": n, "failed": n, "bits": 32}
# - -KnownFile: UTF-8 lines "page_id <TAB> lastModifiedTime" that the SQLite cache already has. A page whose
#   lastModifiedTime equals the known value is skipped. -Full exports every page.
# - Pages in the recycle bin are skipped. OneNote itself is never changed (read-only calls only).
# - Exit codes: 0 = done (some pages may have failed; see exported.tsv), 3 = OneNote could not be opened or listed.
param(
    [Parameter(Mandatory = $true)][string]$OutDir,
    [string]$KnownFile = "",
    [switch]$Full
)

$ErrorActionPreference = "Stop"
$utf8 = New-Object System.Text.UTF8Encoding($false)
$bits = [IntPtr]::Size * 8

function Write-Result([hashtable]$data) {
    $data["bits"] = $bits
    [System.IO.File]::WriteAllText((Join-Path $OutDir "result.json"), ($data | ConvertTo-Json -Compress), $utf8)
}

New-Item -ItemType Directory -Force -Path (Join-Path $OutDir "pages") | Out-Null

$known = @{}
if ($KnownFile -and (Test-Path -LiteralPath $KnownFile)) {
    foreach ($line in [System.IO.File]::ReadAllLines($KnownFile, $utf8)) {
        $parts = $line.Split("`t")
        if ($parts.Length -ge 2 -and $parts[0]) { $known[$parts[0]] = $parts[1] }
    }
}

try {
    $one = New-Object -ComObject OneNote.Application
} catch {
    Write-Result @{ ok = $false; error_code = "no_onenote"; message = $_.Exception.Message }
    exit 3
}

$hierarchy = ""
try {
    $one.GetHierarchy("", 4, [ref]$hierarchy)  # 4 = hsPages
} catch {
    Write-Result @{ ok = $false; error_code = "hierarchy_failed"; message = $_.Exception.Message }
    exit 3
}
[System.IO.File]::WriteAllText((Join-Path $OutDir "hierarchy.xml"), $hierarchy, $utf8)

$doc = New-Object System.Xml.XmlDocument
$doc.LoadXml($hierarchy)
$ns = New-Object System.Xml.XmlNamespaceManager($doc.NameTable)
$ns.AddNamespace("one", $doc.DocumentElement.NamespaceURI)

$rows = New-Object System.Collections.Generic.List[string]
$total = 0; $exported = 0; $failed = 0; $n = 0
foreach ($page in $doc.SelectNodes("//one:Page", $ns)) {
    if ($page.GetAttribute("isInRecycleBin") -eq "true") { continue }
    $inBin = $false
    $parent = $page.ParentNode
    while ($parent -ne $null -and $parent.NodeType -eq [System.Xml.XmlNodeType]::Element) {
        if ($parent.GetAttribute("isRecycleBin") -eq "true" -or $parent.GetAttribute("isInRecycleBin") -eq "true") { $inBin = $true; break }
        $parent = $parent.ParentNode
    }
    if ($inBin) { continue }
    $total++
    $id = $page.GetAttribute("ID")
    $modified = $page.GetAttribute("lastModifiedTime")
    if (-not $Full -and $known.ContainsKey($id) -and $known[$id] -eq $modified) { continue }
    $n++
    $name = "pages/{0:D5}.xml" -f $n
    try {
        $content = ""
        $one.GetPageContent($id, [ref]$content, 0)  # 0 = piBasic (no binary data)
        [System.IO.File]::WriteAllText((Join-Path $OutDir $name), $content, $utf8)
        $link = ""
        try { $one.GetHyperlinkToObject($id, "", [ref]$link) } catch { $link = "" }
        $link = ($link -replace "[`t`r`n]", " ")
        $rows.Add("$id`t$name`tok`t`t$link")
        $exported++
    } catch {
        $message = ($_.Exception.Message -replace "[`t`r`n]", " ")
        $rows.Add("$id`t`terror`t$message")
        $failed++
    }
}
[System.IO.File]::WriteAllText((Join-Path $OutDir "exported.tsv"), (($rows -join "`n") + "`n"), $utf8)
Write-Result @{ ok = $true; pages_total = $total; exported = $exported; failed = $failed }
exit 0
