@echo off

setlocal enabledelayedexpansion

goto :main



REM ================= SUBRUTINAS =================

:verify_process

REM %1 = PID, %2 = python.exe, %3 = script esperado, %4 = puerto, %5 = salida

set "VP_PID=%~1"

set "VP_PY=%~2"

set "VP_SCRIPT=%~3"

set "VP_PORT=%~4"

set "VP_OUT=%~5"

if "!VP_PID!"=="" (

    set "%VP_OUT%=EMPTY"

    goto :eof

)

powershell -NoProfile -NonInteractive -Command "try { $p = Get-CimInstance Win32_Process -Filter ('ProcessId = %VP_PID%') -ErrorAction Stop; if (-not $p) { Write-Output 'NOT_FOUND' } elseif ($p.ExecutablePath -ieq '%VP_PY%' -and $p.CommandLine -and $p.CommandLine.Contains('%VP_SCRIPT%') -and (Get-NetTCPConnection -LocalPort %VP_PORT% -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.OwningProcess -eq %VP_PID% })) { Write-Output 'VERIFIED' } else { Write-Output 'NOT_OURS' } } catch { Write-Output 'ERROR' }" > "%TEMP%\academylab_vp.tmp" 2>nul

set /p VP_VAL=<"%TEMP%\academylab_vp.tmp"

del "%TEMP%\academylab_vp.tmp" 2>nul

set "%VP_OUT%=%VP_VAL%"

goto :eof



:identify_port

REM %1 = puerto, %2 = python.exe, %3 = script esperado, %4 = salida

set "IP_PORT=%~1"

set "IP_PY=%~2"

set "IP_SCRIPT=%~3"

set "IP_OUT=%~4"

powershell -NoProfile -NonInteractive -Command "try { $c = Get-NetTCPConnection -LocalPort %IP_PORT% -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; if (-not $c) { Write-Output 'NONE' } else { $p = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $c.OwningProcess) -ErrorAction SilentlyContinue; if ($p -and $p.ExecutablePath -ieq '%IP_PY%' -and $p.CommandLine -and $p.CommandLine.Contains('%IP_SCRIPT%')) { Write-Output ('VERIFIED:' + $c.OwningProcess) } else { Write-Output 'NOT_OURS' } } } catch { Write-Output 'ERROR' }" > "%TEMP%\academylab_ip.tmp" 2>nul

set /p IP_VAL=<"%TEMP%\academylab_ip.tmp"

del "%TEMP%\academylab_ip.tmp" 2>nul

set "%IP_OUT%=%IP_VAL%"

goto :eof



:port_free

REM %1 = puerto, %2 = salida

set "PF_PORT=%~1"

set "PF_OUT=%~2"

powershell -NoProfile -NonInteractive -Command "try { $c = Get-NetTCPConnection -LocalPort %PF_PORT% -State Listen -ErrorAction SilentlyContinue; if ($c) { Write-Output 'BUSY' } else { Write-Output 'FREE' } } catch { Write-Output 'ERROR' }" > "%TEMP%\academylab_pf.tmp" 2>nul

set /p PF_VAL=<"%TEMP%\academylab_pf.tmp"

del "%TEMP%\academylab_pf.tmp" 2>nul

set "%PF_OUT%=%PF_VAL%"

goto :eof



:wait_port_free

REM %1 = puerto, %2 = intentos

set "WPF_PORT=%~1"

set "WPF_MAX=%~2"

set "WPF_N=0"

:wait_port_free_loop

call :port_free "%WPF_PORT%" WPF_STATE

if "!WPF_STATE!"=="FREE" goto :eof

if !WPF_N! GEQ %WPF_MAX% goto :eof

set /a WPF_N+=1

timeout /t 1 /nobreak >nul

goto :wait_port_free_loop



:read_pid

set "RP_FILE=%~1"

set "RP_OUT=%~2"

set "RP_VAL="

if exist "%RP_FILE%" set /p RP_VAL=<"%RP_FILE%"

set "%RP_OUT%=%RP_VAL%"

goto :eof



:main

echo ========================================

echo   academyLab - Detencion Segura

echo ========================================

echo.



set "PYTHON_EXE=C:\Users\juan\AppData\Local\Programs\Python\Python312\python.exe"

set "PLATFORM_PORT=8765"

set "LAB_PORT=8766"

set "PLATFORM_URL=http://127.0.0.1:%PLATFORM_PORT%"

set "LAB_URL=http://127.0.0.1:%LAB_PORT%"

set "STATE_FILE=%~dp0.academylab_launcher.state"

set "PID_FILE_PLATFORM=%~dp0web\.platform_server.pid"

set "PID_FILE_LAB=%~dp0labs\lab01-aws-production-support\.web_server.pid"



set "PLATFORM_PID="

set "LAB_PID="

set "STOPPED=0"

set "ERROR_COUNT=0"



echo [1/4] Leyendo registros de procesos gestionados...

if exist "%STATE_FILE%" (

    for /f "tokens=1,2 delims==" %%L in (%STATE_FILE%) do (

        if "%%L"=="PLATFORM_PID" set "PLATFORM_PID=%%M"

        if "%%L"=="LAB_PID" set "LAB_PID=%%M"

    )

)

call :read_pid "%PID_FILE_PLATFORM%" PID_FROM_FILE_PLATFORM

if "!PLATFORM_PID!"=="" set "PLATFORM_PID=!PID_FROM_FILE_PLATFORM!"

call :read_pid "%PID_FILE_LAB%" PID_FROM_FILE_LAB

if "!LAB_PID!"=="" set "LAB_PID=!PID_FROM_FILE_LAB!"

echo   PID plataforma registrada: !PLATFORM_PID!

echo   PID LAB 01 registrado:     !LAB_PID!

echo.



echo [2/4] Verificando identidad de procesos antes de detener...

call :verify_process "!PLATFORM_PID!" "%PYTHON_EXE%" "platform_server.py" %PLATFORM_PORT% VP_PLAT_RESULT

echo   Plataforma PID !PLATFORM_PID!: !VP_PLAT_RESULT!

if "!VP_PLAT_RESULT!"=="EMPTY" (

    call :identify_port %PLATFORM_PORT% "%PYTHON_EXE%" "platform_server.py" IP_PLAT

    if "!IP_PLAT:~0,8!"=="VERIFIED" (

        for /f "tokens=2 delims=:" %%P in ("!IP_PLAT!") do set "PLATFORM_PID=%%P"

        set "VP_PLAT_RESULT=VERIFIED"

        echo   Plataforma identificada por puerto 8765 ^(PID !PLATFORM_PID!^).

    )

) else if not "!VP_PLAT_RESULT!"=="VERIFIED" (

    call :identify_port %PLATFORM_PORT% "%PYTHON_EXE%" "platform_server.py" IP_PLAT

    if "!IP_PLAT:~0,8!"=="VERIFIED" (

        for /f "tokens=2 delims=:" %%P in ("!IP_PLAT!") do set "PLATFORM_PID=%%P"

        set "VP_PLAT_RESULT=VERIFIED"

        echo   Plataforma identificada por puerto 8765 ^(PID !PLATFORM_PID!^).

    )

)

call :verify_process "!LAB_PID!" "%PYTHON_EXE%" "web_server.py" %LAB_PORT% VP_LAB_RESULT

echo   LAB 01 PID !LAB_PID!: !VP_LAB_RESULT!

if "!VP_LAB_RESULT!"=="EMPTY" (

    call :identify_port %LAB_PORT% "%PYTHON_EXE%" "web_server.py" IP_LAB

    if "!IP_LAB:~0,8!"=="VERIFIED" (

        for /f "tokens=2 delims=:" %%P in ("!IP_LAB!") do set "LAB_PID=%%P"

        set "VP_LAB_RESULT=VERIFIED"

        echo   LAB 01 identificado por puerto 8766 ^(PID !LAB_PID!^).

    )

) else if not "!VP_LAB_RESULT!"=="VERIFIED" (

    call :identify_port %LAB_PORT% "%PYTHON_EXE%" "web_server.py" IP_LAB

    if "!IP_LAB:~0,8!"=="VERIFIED" (

        for /f "tokens=2 delims=:" %%P in ("!IP_LAB!") do set "LAB_PID=%%P"

        set "VP_LAB_RESULT=VERIFIED"

        echo   LAB 01 identificado por puerto 8766 ^(PID !LAB_PID!^).

    )

)

echo.



echo [3/4] Deteniendo servicios verificados...

if "!VP_PLAT_RESULT!"=="VERIFIED" (

    echo   Solicitando detencion ordenada de la plataforma ^(PID !PLATFORM_PID!^)...

    powershell -NoProfile -NonInteractive -Command "try { $r = Invoke-RestMethod -Uri '%PLATFORM_URL%/api/platform/shutdown' -Method Post -Body '{}' -ContentType 'application/json' -TimeoutSec 10; Write-Output ('SHUTDOWN_OK:' + $r.message) } catch { $response = $_.Exception.Response; if ($response -and $response.StatusCode.value__ -eq 409) { Write-Output 'SHUTDOWN_BUSY' } elseif ($_.Exception.Message -match 'Unable to connect|actively refused|timed out') { Write-Output 'SHUTDOWN_UNREACHABLE' } else { Write-Output ('SHUTDOWN_ERROR:' + $_.Exception.Message) } }" > "%TEMP%\academylab_shutdown.tmp" 2>nul

    set /p SHUTDOWN_VAL=<"%TEMP%\academylab_shutdown.tmp"

    del "%TEMP%\academylab_shutdown.tmp" 2>nul

    echo   Respuesta: !SHUTDOWN_VAL!

    if "!SHUTDOWN_VAL:~0,11!"=="SHUTDOWN_OK" (

        call :wait_port_free %PLATFORM_PORT% 15

        set "STOPPED=1"

        echo   OK: Plataforma detenida.

    ) else if "!SHUTDOWN_VAL:~0,12!"=="SHUTDOWN_BUSY" (

        echo   AVISO: No se detuvo; hay sesiones de laboratorio activas.

        echo   Cierre las pestanas del curso y vuelva a ejecutar detener_academylab.bat.

        set /a ERROR_COUNT+=1

    ) else if "!SHUTDOWN_VAL!"=="SHUTDOWN_UNREACHABLE" (

        echo   AVISO: Plataforma no responde por HTTP. Terminacion verificada por PID.

        taskkill /PID "!PLATFORM_PID!" /F >nul 2>&1

        call :wait_port_free %PLATFORM_PORT% 10

        call :verify_process "!PLATFORM_PID!" "%PYTHON_EXE%" "platform_server.py" %PLATFORM_PORT% VP_PLAT_AFTER

        if "!VP_PLAT_AFTER!"=="VERIFIED" (

            echo   ERROR: No se pudo terminar la plataforma ^(PID !PLATFORM_PID!^).

            set /a ERROR_COUNT+=1

        ) else (

            echo   OK: Plataforma terminada.

            set "STOPPED=1"

        )

    ) else (

        echo   ERROR: Respuesta inesperada ^(!SHUTDOWN_VAL!^).

        set /a ERROR_COUNT+=1

    )

) else (

    echo   Plataforma: no gestionada o no identificada, se omite.

)

echo.



if "!VP_LAB_RESULT!"=="VERIFIED" (

    call :port_free %LAB_PORT% LAB_STILL

    if "!LAB_STILL!"=="BUSY" (

        echo   Verificando si LAB 01 ^(PID !LAB_PID!^) sigue activo...

        powershell -NoProfile -NonInteractive -Command "try { $r = Invoke-RestMethod -Uri '%PLATFORM_URL%/api/lab/manual-stop' -Method Post -Body '{}' -ContentType 'application/json' -TimeoutSec 10; Write-Output ('LAB_STOP_OK:' + $r.message) } catch { $response = $_.Exception.Response; if ($response -and $response.StatusCode.value__ -eq 409) { Write-Output 'LAB_STOP_BUSY' } elseif ($_.Exception.Message -match 'Unable to connect|actively refused|timed out') { Write-Output 'LAB_STOP_UNREACHABLE' } else { Write-Output ('LAB_STOP_ERROR:' + $_.Exception.Message) } }" > "%TEMP%\academylab_labstop.tmp" 2>nul

        set /p LAB_STOP=<"%TEMP%\academylab_labstop.tmp"

        del "%TEMP%\academylab_labstop.tmp" 2>nul

        echo   Respuesta: !LAB_STOP!

        if "!LAB_STOP:~0,11!"=="LAB_STOP_OK" (

            call :wait_port_free %LAB_PORT% 10

            echo   OK: LAB 01 detenido.

            set "STOPPED=1"

        ) else (

            echo   AVISO: No se pudo detener LAB 01 por HTTP. Terminacion verificada por PID.

            taskkill /PID "!LAB_PID!" /F >nul 2>&1

            call :wait_port_free %LAB_PORT% 10

            call :verify_process "!LAB_PID!" "%PYTHON_EXE%" "web_server.py" %LAB_PORT% VP_LAB_AFTER

            if "!VP_LAB_AFTER!"=="VERIFIED" (

                echo   ERROR: No se pudo terminar LAB 01 ^(PID !LAB_PID!^).

                set /a ERROR_COUNT+=1

            ) else (

                echo   OK: LAB 01 terminado.

                set "STOPPED=1"

            )

        )

    ) else (

        echo   LAB 01 ya no responde; puerto 8766 libre.

    )

) else (

    echo   LAB 01: no gestionado o no identificado, se omite.

)

echo.



echo [4/4] Limpiando archivos de estado y PID...

if exist "%PID_FILE_PLATFORM%" del "%PID_FILE_PLATFORM%" 2>nul

if exist "%PID_FILE_LAB%" del "%PID_FILE_LAB%" 2>nul

if exist "%STATE_FILE%" del "%STATE_FILE%" 2>nul

echo   Archivos temporales eliminados.

echo.



echo ----------------------------------------

echo   Resumen de detencion

echo ----------------------------------------

if %ERROR_COUNT% EQU 0 (

    if "!STOPPED!"=="1" (

        echo   Servicios detenidos correctamente.

    ) else (

        echo   No habia servicios gestionados para detener.

    )

) else (

    echo   Se detectaron %ERROR_COUNT% problema^(s^) durante la detencion.

    echo   Algunos procesos pueden seguir activos.

)

echo.

echo Para reiniciar, ejecute iniciar_academylab.bat

echo.

pause

exit /b 0

