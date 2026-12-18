@echo off
setlocal enabledelayedexpansion
goto :main

REM ================= SUBRUTINAS =================
:health_check
REM %1 = URL base, %2 = servicio esperado, %3 = variable de salida
set "HC_URL=%~1"
set "HC_SERVICE=%~2"
set "HC_OUT=%~3"
powershell -NoProfile -NonInteractive -Command "try { $r = Invoke-RestMethod -Uri '%HC_URL%/api/health' -TimeoutSec 2; if ($r.status -eq 'ok' -and $r.service -eq '%HC_SERVICE%') { Write-Output 'HEALTHY' } elseif ($r.status -eq 'ok') { Write-Output ('WRONG_SERVICE:' + $r.service) } else { Write-Output 'UNHEALTHY' } } catch { Write-Output 'UNREACHABLE' }" > "%TEMP%\academylab_hc.tmp" 2>nul
set /p HC_VAL=<"%TEMP%\academylab_hc.tmp"
del "%TEMP%\academylab_hc.tmp" 2>nul
set "%HC_OUT%=%HC_VAL%"
goto :eof

:port_owner
REM %1 = puerto, %2 = variable de salida
set "PO_PORT=%~1"
set "PO_OUT=%~2"
powershell -NoProfile -NonInteractive -Command "try { $c = Get-NetTCPConnection -LocalPort %PO_PORT% -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; if ($c) { $p = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $c.OwningProcess) -ErrorAction SilentlyContinue; if ($p) { Write-Output ('OCCUPIED:' + $c.OwningProcess + ':' + $p.Name) } else { Write-Output ('OCCUPIED:' + $c.OwningProcess + ':unknown') } } else { Write-Output 'FREE' } } catch { Write-Output 'ERROR' }" > "%TEMP%\academylab_po.tmp" 2>nul
set /p PO_VAL=<"%TEMP%\academylab_po.tmp"
del "%TEMP%\academylab_po.tmp" 2>nul
set "%PO_OUT%=%PO_VAL%"
goto :eof

:read_pid
REM %1 = archivo PID, %2 = variable de salida
set "RP_FILE=%~1"
set "RP_OUT=%~2"
set "RP_VAL="
if exist "%RP_FILE%" (
    set /p RP_VAL=<"%RP_FILE%"
)
set "%RP_OUT%=%RP_VAL%"
goto :eof

:wait_for_health
REM %1 = URL, %2 = servicio, %3 = variable resultado, %4 = intentos maximos
set "WF_URL=%~1"
set "WF_SERVICE=%~2"
set "WF_OUT=%~3"
set "WF_MAX=%~4"
set "WF_N=0"
:wait_for_health_loop
call :health_check "%WF_URL%" "%WF_SERVICE%" WF_HEALTH
if "!WF_HEALTH!"=="HEALTHY" (
    set "%WF_OUT%=HEALTHY"
    goto :eof
)
if !WF_N! GEQ %WF_MAX% (
    set "%WF_OUT%=TIMEOUT"
    goto :eof
)
set /a WF_N+=1
timeout /t 1 /nobreak >nul
goto :wait_for_health_loop

:main
echo ========================================
echo   academyLab - Iniciador Unico y Seguro
echo ========================================
echo.

set "PYTHON_EXE=C:\Users\juan\AppData\Local\Programs\Python\Python312\python.exe"
set "WEB_DIR=%~dp0web"
set "LAB_DIR=%~dp0labs\lab01-aws-production-support"
set "PLATFORM_SERVER=%WEB_DIR%\platform_server.py"
set "LAB_SERVER=%LAB_DIR%\scripts\web_server.py"
set "PLATFORM_PORT=8765"
set "LAB_PORT=8766"
set "PLATFORM_URL=http://127.0.0.1:%PLATFORM_PORT%"
set "LAB_URL=http://127.0.0.1:%LAB_PORT%"
set "STATE_FILE=%~dp0.academylab_launcher.state"
set "PID_FILE_PLATFORM=%~dp0web\.platform_server.pid"
set "PID_FILE_LAB=%~dp0labs\lab01-aws-production-support\.web_server.pid"

set "PLATFORM_PID="
set "LAB_PID="
set "PLATFORM_READY=0"
set "LAB_READY=0"
set "ERROR_COUNT=0"
set "ERR_PLATFORM="
set "ERR_LAB="

if exist "%STATE_FILE%" del "%STATE_FILE%" 2>nul

echo [1/7] Verificando Python 3.12...
if not exist "%PYTHON_EXE%" (
    echo   ERROR: Python 3.12 no encontrado:
    echo     %PYTHON_EXE%
    set /a ERROR_COUNT+=1
) else (
    echo   OK: %PYTHON_EXE%
)
echo.

echo [2/7] Verificando archivos de servidor...
if not exist "%PLATFORM_SERVER%" (
    echo   ERROR: Falta %PLATFORM_SERVER%
    set /a ERROR_COUNT+=1
) else (
    echo   OK: platform_server.py
)
if not exist "%LAB_SERVER%" (
    echo   ERROR: Falta %LAB_SERVER%
    set /a ERROR_COUNT+=1
) else (
    echo   OK: web_server.py ^(LAB 01^)
)
echo.

if %ERROR_COUNT% GTR 0 (
    echo ERROR: No se pueden continuar los pasos previos. Corrija lo anterior.
    pause
    exit /b 1
)

echo [3/7] Comprobando puertos 8765 y 8766...
call :health_check "%PLATFORM_URL%" "academylab" PLAT_HEALTH
if "!PLAT_HEALTH!"=="HEALTHY" (
    set "PLATFORM_READY=1"
    call :read_pid "%PID_FILE_PLATFORM%" PLATFORM_PID
    echo   Puerto 8765: academyLab activo ^(PID !PLATFORM_PID!^) - se reutiliza.
) else if "!PLAT_HEALTH!"=="UNREACHABLE" (
    call :port_owner 8765 PLAT_PORT
    if "!PLAT_PORT!"=="FREE" (
        echo   Puerto 8765: libre. Se iniciara el servidor principal.
    ) else if "!PLAT_PORT:~0,8!"=="OCCUPIED" (
        echo   Puerto 8765: ocupado por proceso desconocido ^(!PLAT_PORT!^).
        echo   No se finalizara proceso no identificado.
        set /a ERROR_COUNT+=1
        set "ERR_PLATFORM=Puerto 8765 ocupado por servicio no academylab"
    ) else (
        echo   Puerto 8765: estado indeterminado ^(!PLAT_PORT!^).
        set /a ERROR_COUNT+=1
        set "ERR_PLATFORM=No se pudo determinar el estado del puerto 8765"
    )
) else (
    echo   Puerto 8765: servicio existente pero no es academyLab ^(!PLAT_HEALTH!^).
    set /a ERROR_COUNT+=1
    set "ERR_PLATFORM=Puerto 8765 ocupado por servicio no academylab"
)
echo.

call :health_check "%LAB_URL%" "aws-lab-01" LAB_HEALTH
if "!LAB_HEALTH!"=="HEALTHY" (
    set "LAB_READY=1"
    call :read_pid "%PID_FILE_LAB%" LAB_PID
    echo   Puerto 8766: LAB 01 activo ^(PID !LAB_PID!^) - se reutiliza.
) else if "!LAB_HEALTH!"=="UNREACHABLE" (
    call :port_owner 8766 LAB_PORT
    if "!LAB_PORT!"=="FREE" (
        echo   Puerto 8766: libre. Se iniciara el servidor del LAB 01.
    ) else if "!LAB_PORT:~0,8!"=="OCCUPIED" (
        echo   Puerto 8766: ocupado por proceso desconocido ^(!LAB_PORT!^).
        echo   No se finalizara proceso no identificado.
        set /a ERROR_COUNT+=1
        set "ERR_LAB=Puerto 8766 ocupado por servicio no aws-lab-01"
    ) else (
        echo   Puerto 8766: estado indeterminado ^(!LAB_PORT!^).
        set /a ERROR_COUNT+=1
        set "ERR_LAB=No se pudo determinar el estado del puerto 8766"
    )
) else (
    echo   Puerto 8766: servicio existente pero no es aws-lab-01 ^(!LAB_HEALTH!^).
    set /a ERROR_COUNT+=1
    set "ERR_LAB=Puerto 8766 ocupado por servicio no aws-lab-01"
)
echo.

echo [4/7] Iniciando servicios faltantes...
if "!PLATFORM_READY!"=="0" (
    if defined ERR_PLATFORM (
        echo   SALTADO: plataforma no iniciada ^(!ERR_PLATFORM!^).
    ) else (
        echo   Iniciando plataforma en puerto 8765...
        start "academyLab - plataforma" /D "%WEB_DIR%" "%PYTHON_EXE%" "%PLATFORM_SERVER%"
        call :wait_for_health "%PLATFORM_URL%" "academylab" PLAT_WAIT_HEALTH 60
        if "!PLAT_WAIT_HEALTH!"=="HEALTHY" (
            set "PLATFORM_READY=1"
call :read_pid "%PID_FILE_PLATFORM%" PLATFORM_PID

    if "!PLATFORM_PID!"=="" (

        call :port_owner 8765 PLAT_PID_OWNER

        if "!PLAT_PID_OWNER:~0,9!"=="OCCUPIED" (

            for /f "tokens=2 delims=:" %%P in ("!PLAT_PID_OWNER!") do set "PLATFORM_PID=%%P"

        )

    )
            echo   OK: plataforma respondio en http://127.0.0.1:8765 ^(PID !PLATFORM_PID!^)
        ) else (
            echo   ERROR: La plataforma no respondio en el tiempo esperado.
            set /a ERROR_COUNT+=1
            set "ERR_PLATFORM=Plataforma no respondió al iniciar"
        )
    )
) else (
    echo   Plataforma ya activa, no se inicia nuevamente.
)
echo.

if "!LAB_READY!"=="0" (
    if defined ERR_LAB (
        echo   SALTADO: LAB 01 no iniciado ^(!ERR_LAB!^).
    ) else (
echo   Iniciando servidor LAB 01 en puerto 8766...
        powershell -NoProfile -NonInteractive -Command "try { $r = Invoke-RestMethod -Uri '%PLATFORM_URL%/api/lab/start' -Method Post -Body '{}' -ContentType 'application/json' -Headers @{ Origin = 'http://127.0.0.1:8765' } -TimeoutSec 10; Write-Output ('LAB_START_OK:' + $r.message) } catch { Write-Output ('LAB_START_ERROR:' + $_.Exception.Message) }" > "%TEMP%\academylab_labstart.tmp" 2>nul
        set /p LAB_START=<"%TEMP%\academylab_labstart.tmp"
        del "%TEMP%\academylab_labstart.tmp" 2>nul
        echo   Respuesta: !LAB_START!
        call :wait_for_health "%LAB_URL%" "aws-lab-01" LAB_WAIT_HEALTH 60
        if "!LAB_WAIT_HEALTH!"=="HEALTHY" (
            set "LAB_READY=1"
call :read_pid "%PID_FILE_LAB%" LAB_PID

    if "!LAB_PID!"=="" (

        call :port_owner 8766 LAB_PID_OWNER

        if "!LAB_PID_OWNER:~0,9!"=="OCCUPIED" (

            for /f "tokens=2 delims=:" %%P in ("!LAB_PID_OWNER!") do set "LAB_PID=%%P"

        )

    )
            echo   OK: LAB 01 respondio en http://127.0.0.1:8766 ^(PID !LAB_PID!^)
        ) else (
            echo   ERROR: El servidor LAB 01 no respondio en el tiempo esperado.
            set /a ERROR_COUNT+=1
            set "ERR_LAB=LAB 01 no respondió al iniciar"
        )
    )
) else (
    echo   LAB 01 ya activo, no se inicia nuevamente.
)
echo.

echo [5/7] Registrando procesos gestionados...
(
    echo PLATFORM_PID=!PLATFORM_PID!
    echo LAB_PID=!LAB_PID!
    echo PLATFORM_READY=!PLATFORM_READY!
    echo LAB_READY=!LAB_READY!
) > "%STATE_FILE%"
echo   Estado guardado en %STATE_FILE%
echo.

echo [6/7] Abriendo interfaz de usuario...
if "!PLATFORM_READY!"=="1" (
    start "" "%PLATFORM_URL%"
    echo   OK: Navegador abierto en %PLATFORM_URL%
) else (
    echo   SALTADO: la plataforma no esta disponible.
)
echo.

echo [7/7] Resumen de servicios
echo ----------------------------------------
echo   Plataforma ^(8765^): !PLATFORM_READY!   PID: !PLATFORM_PID!   URL: %PLATFORM_URL%
echo   LAB 01 ^(8766^):     !LAB_READY!         PID: !LAB_PID!        URL: %LAB_URL%
echo ----------------------------------------
if %ERROR_COUNT% GTR 0 (
    echo.
    echo ADVERTENCIA: Se detectaron %ERROR_COUNT% error^(es^).
    if defined ERR_PLATFORM echo     - !ERR_PLATFORM!
    if defined ERR_LAB echo     - !ERR_LAB!
    echo.
    echo Algunos servicios no pudieron iniciarse. Revise los mensajes anteriores.
) else (
    echo.
    echo academyLab esta listo. Use detener_academylab.bat para detenerlo de forma segura.
)
echo.
pause
exit /b 0
