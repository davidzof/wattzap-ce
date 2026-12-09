
@echo off
setlocal

REM Change to the directory containing this script
cd /d "%~dp0"

REM Prefer JAVA_HOME if set, otherwise use java from PATH
if defined JAVA_HOME (
    set "JAVA=%JAVA_HOME%\bin\java.exe"
) else (
    set "JAVA=java"
)

REM Launch Wattzap
"%JAVA%" ^
    -Dfile.encoding=UTF-8 ^
    -Dsun.stdout.encoding=UTF-8 ^
    -Dsun.stderr.encoding=UTF-8 ^
    --add-opens=java.base/java.lang.ref=ALL-UNNAMED ^
    -Dlog4j.logger.level=INFO ^
    -jar wattzap-all.jar %*

endlocal




