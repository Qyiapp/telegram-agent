#!/usr/bin/env bash
# Загрузка проекта на GitHub (macOS / Linux).
# Запуск из папки проекта:  bash upload_mac_linux.sh

set -u
cd "$(dirname "$0")" || exit 1

echo "============================================"
echo "  Загрузка проекта на GitHub"
echo "============================================"
echo

if ! command -v git >/dev/null 2>&1; then
  echo "[!] Git не найден. Установите его и запустите скрипт снова:"
  echo "    macOS:               xcode-select --install"
  echo "    Linux (Debian/Ubuntu): sudo apt install git"
  read -r -p "Нажмите Enter для выхода..."
  exit 1
fi

if [ ! -f .github/workflows/bot.yml ]; then
  echo "[!] Запустите скрипт из папки проекта telegram-agent."
  read -r -p "Нажмите Enter для выхода..."
  exit 1
fi

printf "Вставьте адрес репозитория (например https://github.com/ivan/telegram-agent.git) и нажмите Enter: "
read -r REPO_URL
if [ -z "${REPO_URL:-}" ]; then
  echo "[!] Адрес не введён."
  exit 1
fi

echo
echo "[*] Готовлю файлы..."
git init -q
git add -A
git commit -q -m "Личный ИИ-агент: обновление" || echo "[*] Изменений нет - обновляю только адрес репозитория."
git branch -M main 2>/dev/null
git remote remove origin 2>/dev/null
git remote add origin "$REPO_URL"

echo "[*] Отправляю на GitHub..."
echo "    (Git может спросить логин и пароль: логин - ник на GitHub,"
echo "     вместо пароля - токен github.com -> Settings -> Developer settings -> Tokens (classic), право repo)"
if ! git push -u origin main; then
  echo
  echo "[!] Отправка не удалась. Частые причины:"
  echo "    1. Репозиторий создан с README или лицензией - создайте новый ПУСТОЙ"
  echo "       (без README, без .gitignore, без лицензии)."
  echo "    2. Неверный адрес - скопируйте его на странице репозитория кнопкой Code."
  echo "    3. Вводили пароль вместо токена - нужен токен с правом repo."
  read -r -p "Нажмите Enter для выхода..."
  exit 1
fi

echo
echo "============================================"
echo "  Готово! Файлы на GitHub."
echo "  Дальше по README: Шаг 5 - секреты,"
echo "  Шаг 6 - первый запуск в Actions."
echo "============================================"
