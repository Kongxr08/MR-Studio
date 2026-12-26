@echo off
setlocal
echo === Building MR Studio Native C DSP & Windows Launcher ===

rem 1. Compile Native C (-O3 SIMD) Photo Retouch DSP DLL
set "GCC=D:\msys2\ucrt64\bin\gcc.exe"
if not exist "%GCC%" set "GCC=gcc"
"%GCC%" -O3 -ffast-math -shared -static-libgcc -Wall src\mr_retouch_dsp.c -o mr_app\mr_retouch_dsp_v5.dll -lm
if errorlevel 1 (
    echo [ERROR] Failed to compile mr_retouch_dsp_v5.dll
    exit /b 1
)

rem 2. Compile Native Windows x64 Launcher MR.exe
set "CSC=C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
"%CSC%" /nologo /target:winexe /platform:x64 /unsafe /optimize+ /win32icon:assets\MR.ico /out:MR.exe src\MRHost.cs
if errorlevel 1 (
    echo [ERROR] Failed to compile MR.exe
    exit /b 1
)

echo === Build Successful: MR.exe + mr_app\mr_retouch_dsp_v5.dll ===
