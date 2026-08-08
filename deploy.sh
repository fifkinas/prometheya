#!/bin/bash
echo "======================================"
echo "🚀 PROMETHEYA ERP: Автоматичний Деплой"
echo "======================================"

echo "🛑 1. Зупиняємо старі контейнери..."
docker-compose down

echo "⚙️ 2. Застосовуємо бойові налаштування..."
if [ -f "./Backend/.env.prod" ]; then
    # Copy the server config over and make it the active one
    cp ./Backend/.env.prod ./Backend/.env
    echo "✅ Бойовий .env.prod успішно застосовано!"
else
    echo "⚠️ УВАГА: Файл ./Backend/.env.prod не знайдено. Використовується поточний .env"
fi

echo "🏗 3. Збираємо нові образи (frontend & backend)..."
docker-compose build

echo "🟢 4. Запускаємо систему..."
docker-compose up -d

echo "======================================"
echo "✅ УСПІХ! Завод оновлено і запущено!"
echo "======================================"