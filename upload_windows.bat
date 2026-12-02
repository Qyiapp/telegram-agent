@echo off
chcp 65001 >nul
setlocal

echo ============================================
echo   Загрузка проекта на GitHub
echo ============================================
echo.

where git >nul 2>nul
if errorlevel 1 (
    echo [!] Git не найден.
    echo     Скачайте и установите: https://git-scm.com/download/win
    echo     После установки запустите этот файл ещё раз.
    pause
    exit /b 1
)

if not exist .github\workflows\bot.yml (
    echo [!] Запустите этот файл из папки проекта telegram-agent.
    pause
    exit /b 1
)

set "REPO_URL="
set /p REPO_URL="Вставьте адрес репозитория (например https://github.com/ivan/telegram-agent.git) и нажмите Enter: "

if not defined REPO_URL (
    echo [!] Адрес не введён.
    pause
    exit /b 1
)

echo.
echo [*] Готовлю файлы...
git init -q
git add -A
git commit -q -m "Личный ИИ-агент: обновление" || echo [*] Изменений нет - обновляю только адрес репозитория.
git branch -M main
git remote remove origin >nul 2>nul
git remote add origin "%REPO_URL%"

echo [*] Отправляю на GitHub...
echo     (при первом запуске может открыться окно браузера - войдите в GitHub)
git push -u origin main
if errorlevel 1 (
    echo.
    echo [!] Отправка не удалась. Частые причины:
    echo     1. Репозиторий создан с README или лицензией - создайте новый ПУСТОЙ
    echo        ^(без README, без .gitignore, без лицензии^).
    echo     2. Неверный адрес - скопируйте его на странице репозитория кнопкой Code.
    echo     3. Не выполнили вход - снова запустите файл и войдите в браузере.
    pause
    exit /b 1
)

echo.
echo ============================================
echo   Готово! Файлы на GitHub.
echo   Дальше по README: Шаг 5 - секреты,
echo   Шаг 6 - первый запуск в Actions.
echo ============================================
pause
