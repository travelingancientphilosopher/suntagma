Attribute VB_Name = "VolumeCompare"
' One-time setup (macOS Word, but this VBA is identical on Windows):
'
'   1. Open Word.
'   2. Tools > Macro > Visual Basic Editor (or Alt+F11 on Windows;
'      on Mac it's under the Developer tab, or Tools > Macro > Visual
'      Basic Editor if you don't have Developer shown).
'   3. In the Project pane, find "Normal" (your global template) ->
'      right-click -> Insert -> Module.
'   4. Paste this entire file's contents into that new module.
'   5. Save (Cmd+S) -- Word will ask to keep Normal.dotm macro-enabled;
'      say yes. Close the VBA editor.
'   6. Quit and reopen Word once so Normal.dotm reloads with the macro.
'
' After that, scripts/compare_docx_word.py can call this over
' AppleScript/osascript without any further manual steps -- see that
' script's docstring for the exact command it runs.
'
' This takes NO arguments (a bare "run VB macro macro name ..." AppleScript
' call, not the "macro parameters {...}" form, which Word's AppleScript
' dictionary rejected in testing). Instead it reads the three file paths
' -- original, revised, output -- from a fixed plain-text file that
' compare_docx_word.py writes immediately before invoking this macro, one
' path per line, in that order.
'
' This is the same Application.CompareDocuments call behind Word's own
' Review > Compare button, just driven from a file instead of a dialog:
' opens the two input files read-only and hidden, runs the compare, saves
' the result to outputPath, and closes everything without leaving open
' windows or prompting to save.

Sub CompareDocsCLI()
    Dim argsPath As String
    Dim originalPath As String
    Dim revisedPath As String
    Dim outputPath As String
    Dim fileNum As Integer

    argsPath = Environ("HOME") & "/.visions_compare_args.txt"

    fileNum = FreeFile
    Open argsPath For Input As #fileNum
    Line Input #fileNum, originalPath
    Line Input #fileNum, revisedPath
    Line Input #fileNum, outputPath
    Close #fileNum

    Dim originalDoc As Document
    Dim revisedDoc As Document
    Dim compareDoc As Document

    Set originalDoc = Documents.Open(FileName:=originalPath, ReadOnly:=True, Visible:=False, AddToRecentFiles:=False)
    Set revisedDoc = Documents.Open(FileName:=revisedPath, ReadOnly:=True, Visible:=False, AddToRecentFiles:=False)

    Set compareDoc = Application.CompareDocuments( _
        OriginalDocument:=originalDoc, _
        RevisedDocument:=revisedDoc, _
        Destination:=wdCompareDestinationNew, _
        Granularity:=wdGranularityWordLevel, _
        CompareFormatting:=True, _
        CompareCaseChanges:=True, _
        CompareWhitespace:=True, _
        CompareTables:=True, _
        CompareHeaders:=True, _
        CompareFootnotes:=True, _
        CompareTextboxes:=True, _
        CompareFields:=True, _
        CompareComments:=True, _
        CompareMoves:=True, _
        RevisedAuthor:="Editor", _
        IgnoreAllComparisonWarnings:=True)

    compareDoc.SaveAs2 FileName:=outputPath, FileFormat:=wdFormatXMLDocument
    compareDoc.Close SaveChanges:=False
    originalDoc.Close SaveChanges:=False
    revisedDoc.Close SaveChanges:=False
End Sub
