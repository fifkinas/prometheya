@echo off
rem
rem Turn a CAD .glb export into the file the panel will accept. Windows.
rem
rem     scripts\model-pipeline\prepare.cmd 6S3P_50S_STR.glb 6s3p.glb
rem
rem The same passes in the same order as prepare.sh -- seven, and `simplify`
rem after `weld` for an export over 500 000 triangles -- which is the file to
rem read for why each one is there and why `optimize`, `instance`, `join`,
rem `flatten` and `palette` must never be added to the chain. The short version,
rem because it is the pair of mistakes that costs a whole re-export: bare
rem `optimize` measured 113 MB against the 4.6 MB this chain produces, and
rem `instance` deletes the node names the viewer's checkboxes stand on to save
rem 17 KB. The one ordering constraint worth repeating here as well: `resize`
rem resizes PNG and JPEG textures, so it must run BEFORE `webp` -- reversed, it
rem recognises nothing, reports success and ships 1024s.
rem
rem This copy exists because the engineer machine is Windows and the CAD sits on
rem it. Both files are edited together; if they ever disagree, prepare.sh is the
rem one that was measured.
rem
rem `call` in front of every npx: npx is npx.cmd, a batch file, and a batch file
rem invoked from a batch file without `call` never returns control. Without it
rem this script would run pass one and exit, reporting nothing wrong.

setlocal enabledelayedexpansion

set "CLI=@gltf-transform/cli@4.5.0"

set "IN=%~1"
set "OUT=%~2"

if "%IN%"=="" goto :usage
if "%OUT%"=="" goto :usage

if not exist "%IN%" (
    >&2 echo %IN%: not a file
    exit /b 1
)

rem Writing the output over the input would destroy the CAD export, and the
rem export is the only thing that can be re-run when a pass turns out to have
rem been wrong. Compared as the expanded full paths, because "model.glb" and
rem ".\model.glb" are the same file and the plain string compare would miss it.
for %%A in ("%IN%")  do set "FULL_IN=%%~fA"
for %%A in ("%OUT%") do set "FULL_OUT=%%~fA"
if /i "!FULL_IN!"=="!FULL_OUT!" (
    >&2 echo input and output are the same file: %IN%
    >&2 echo Keep the CAD export. Write the result beside it under another name.
    exit /b 2
)

where npx >nul 2>nul
if errorlevel 1 (
    >&2 echo npx not found. Install Node.js 18 or newer; nothing else is needed.
    exit /b 1
)

rem Every intermediate lands in one throwaway directory that goes at the end,
rem including when a pass fails. Seven passes leave six intermediates, each of
rem them a multi-megabyte half-finished model, and a chain that died at step
rem four used to leave them beside the CAD export where the next person picked
rem one up as the finished file.
set "WORK=%TEMP%\prometheya-model-%RANDOM%%RANDOM%"
mkdir "%WORK%" || exit /b 1

for %%A in ("%IN%") do set "SIZE_IN=%%~zA"

echo %IN% -^> %OUT%
echo   in   !SIZE_IN! bytes

rem The triangle count and the `simplify` ratio, from the server's own
rem validator, exactly as prepare.sh reads them: one line «TRIANGLES RATIO»,
rem RATIO «-» under the 500 000 ceiling. Exit 2 is a refusal and stops here;
rem any other failure means this machine cannot run the validator, and the
rem step is skipped -- the server simplifies a heavy model on upload.
set "RATIO=-"
set "STATUS=1"
where python >nul 2>nul
if errorlevel 1 goto :counted
python "%~dp0..\check_model.py" "%IN%" --simplify-ratio > "%WORK%\count.txt" 2>nul
set "STATUS=%errorlevel%"
:counted
if "%STATUS%"=="2" (
    >&2 type "%WORK%\count.txt"
    goto :failed
)
if "%STATUS%"=="0" (
    for /f "usebackq tokens=1,2" %%A in ("%WORK%\count.txt") do (
        set "TRIANGLES=%%A"
        set "RATIO=%%B"
    )
    echo   !TRIANGLES! triangles
) else (
    echo   triangles not counted: scripts\check_model.py does not run here.
    echo   No simplify step; the server simplifies a heavy model on upload.
)

echo   1  metalrough
call npx -y %CLI% metalrough "%IN%" "%WORK%\1.glb"
if errorlevel 1 goto :failed

echo   2  dedup
call npx -y %CLI% dedup "%WORK%\1.glb" "%WORK%\2.glb"
if errorlevel 1 goto :failed

echo   3  prune
call npx -y %CLI% prune "%WORK%\2.glb" "%WORK%\3.glb"
if errorlevel 1 goto :failed

echo   4  weld
call npx -y %CLI% weld "%WORK%\3.glb" "%WORK%\4.glb"
if errorlevel 1 goto :failed

if "!RATIO!"=="-" goto :textures
echo   4s simplify
call npx -y %CLI% simplify "%WORK%\4.glb" "%WORK%\4s.glb" --ratio !RATIO! --error 0.001
if errorlevel 1 goto :failed
move /y "%WORK%\4s.glb" "%WORK%\4.glb" >nul
:textures

echo   5  resize
call npx -y %CLI% resize "%WORK%\4.glb" "%WORK%\5.glb" --width 512 --height 512
if errorlevel 1 goto :failed

echo   6  webp
call npx -y %CLI% webp "%WORK%\5.glb" "%WORK%\6.glb" --quality 80
if errorlevel 1 goto :failed

echo   7  quantize
call npx -y %CLI% quantize "%WORK%\6.glb" "%OUT%"
if errorlevel 1 goto :failed

for %%A in ("%OUT%") do set "SIZE_OUT=%%~zA"
echo   out  !SIZE_OUT! bytes
echo.
echo Now check it against the same validator the upload uses:
echo     python scripts\check_model.py "%OUT%" --owner battery
echo.
echo That prints the gzipped length as well, which is what actually goes over
echo the plant Wi-Fi: catalog_media stores the gzipped bytes.

rd /s /q "%WORK%" 2>nul
endlocal
exit /b 0

:failed
rem The pass that failed printed its own diagnosis above; repeating it here in
rem different words would only compete with it. Say which pass, and stop.
>&2 echo.
>&2 echo The chain stopped. The pass above printed why.
rd /s /q "%WORK%" 2>nul
endlocal
exit /b 1

:usage
>&2 echo usage: %~nx0 INPUT.glb OUTPUT.glb
>&2 echo.
>&2 echo Both paths are required. Writing the output over the input would destroy
>&2 echo the CAD export, and the export is the only thing that can be re-run when
>&2 echo a pass turns out to have been wrong.
endlocal
exit /b 2
