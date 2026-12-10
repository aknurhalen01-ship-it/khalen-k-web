# Проверка всех регулярных выражений K-Ai APPK настоящим движком ICU4C (тот же движок, что в Android).
# В Windows 10 (1903+) ICU поставляется как системная библиотека icu.dll.
# 1) .\gradlew.bat testDebugUnitTest --tests "*RegexDumpTest*"  — выгрузка в app\build\regex-dump
# 2) powershell -ExecutionPolicy Bypass -File tools\icu-regex-check.ps1
# Скрипт: (а) компилирует каждое выражение с флагами Android (как Pattern.compile на Android 12 — флаги
# CASE_INSENSITIVE|COMMENTS|MULTILINE|DOTALL|UNIX_LINES передаются в ICU как есть);
# (б) сверяет найденные совпадения на образцах текста с результатами JVM из unit-теста.
param([string]$Dump = (Join-Path $PSScriptRoot '..\app\build\regex-dump'))

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Collections.Generic;
public static class Icu {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct UParseError {
        public int line; public int offset;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)] public char[] pre;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)] public char[] post;
    }
    [DllImport("icu.dll", CharSet = CharSet.Unicode)] static extern IntPtr uregex_open(string p, int len, uint flags, ref UParseError pe, ref int status);
    [DllImport("icu.dll")] static extern void uregex_close(IntPtr r);
    [DllImport("icu.dll", CharSet = CharSet.Unicode)] static extern void uregex_setText(IntPtr r, string t, int len, ref int status);
    [DllImport("icu.dll")] static extern sbyte uregex_findNext(IntPtr r, ref int status);
    [DllImport("icu.dll")] static extern int uregex_start(IntPtr r, int g, ref int status);
    [DllImport("icu.dll")] static extern int uregex_end(IntPtr r, int g, ref int status);
    [DllImport("icu.dll")] static extern IntPtr u_errorName(int code);
    public static string Name(int s) { return Marshal.PtrToStringAnsi(u_errorName(s)); }
    // null — выражение компилируется; иначе код ошибки ICU и позиция
    public static string Compile(string p, uint flags) {
        var pe = new UParseError(); int st = 0;
        IntPtr r = uregex_open(p, p.Length, flags, ref pe, ref st);
        if (st > 0) return Name(st) + " @" + pe.offset;
        uregex_close(r); return null;
    }
    public static string Matches(string p, uint flags, string text) {
        var pe = new UParseError(); int st = 0;
        IntPtr r = uregex_open(p, p.Length, flags, ref pe, ref st);
        if (st > 0) return "ERR " + Name(st);
        try {
            uregex_setText(r, text, text.Length, ref st);
            var outp = new List<string>();
            while (uregex_findNext(r, ref st) != 0 && st <= 0) {
                outp.Add(uregex_start(r, 0, ref st) + "-" + uregex_end(r, 0, ref st));
            }
            if (st > 0) return "ERR " + Name(st);
            return string.Join(",", outp);
        } finally { uregex_close(r); }
    }
}
'@

$icuFlagsMask = 2 -bor 4 -bor 8 -bor 32 -bor 1   # CASE_INSENSITIVE | COMMENTS | MULTILINE | DOTALL | UNIX_LINES
$utf8 = [Text.Encoding]::UTF8
$pats = Get-Content (Join-Path $Dump 'patterns.tsv') -Encoding UTF8 | ForEach-Object {
    $c = $_ -split "`t"
    [pscustomobject]@{ Owner = $c[0]; Flags = [uint32]([int]$c[1] -band $icuFlagsMask); Src = $utf8.GetString([Convert]::FromBase64String($c[2])) }
}
$corpus = Get-Content (Join-Path $Dump 'corpus.tsv') -Encoding UTF8 | ForEach-Object { $utf8.GetString([Convert]::FromBase64String($_)) }

$compileErrors = 0
for ($i = 0; $i -lt $pats.Count; $i++) {
    $e = [Icu]::Compile($pats[$i].Src, $pats[$i].Flags)
    if ($e) {
        $compileErrors++
        $s = $pats[$i].Src; if ($s.Length -gt 160) { $s = $s.Substring(0, 160) + '…' }
        Write-Output ("НЕ КОМПИЛИРУЕТСЯ [{0} #{1}] {2}: {3}" -f $pats[$i].Owner, $i, $e, $s)
    }
}

$diff = 0
$matchFile = Join-Path $Dump 'matches.tsv'
if (Test-Path $matchFile) {
    foreach ($line in Get-Content $matchFile -Encoding UTF8) {
        $c = $line -split "`t", 3
        $p = $pats[[int]$c[0]]; $text = $corpus[[int]$c[1]]; $jvm = $c[2]
        $icu = [Icu]::Matches($p.Src, $p.Flags, $text)
        if ($icu -ne $jvm -and -not $icu.StartsWith('ERR')) {
            $diff++
            if ($diff -le 40) { Write-Output ("РАЗНИЦА [{0} #{1}] текст {2}: JVM={3} ICU={4}" -f $p.Owner, $c[0], $c[1], $jvm, $icu) }
        }
    }
}
Write-Output ("Итого: выражений {0}, не компилируются в ICU: {1}, расхождений JVM/ICU на образцах: {2}" -f $pats.Count, $compileErrors, $diff)
if ($compileErrors -gt 0 -or $diff -gt 0) { exit 1 }
