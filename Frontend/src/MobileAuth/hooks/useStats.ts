import { useState, useEffect, useCallback } from 'react';

const STATS_API_BASE = '/api/v1/stats';

export function useStats(workerNumber: string) {
    const [stats, setStats] = useState<any>(null);

    // Обернули в useCallback, чтобы её можно было вызывать извне
    const fetchStats = useCallback(() => {
        if (workerNumber) {
            // Авторизація йде виключно через httpOnly-cookie.
            // Заголовок admin-code із сирим табельним номером прибрано:
            // на сервері він давав повний доступ без жодного пароля.
            fetch(`${STATS_API_BASE}/${workerNumber}`, { credentials: 'include' })
                .then(res => res.json())
                .then(data => {
                    if (data.status === 'success') setStats(data.data);
                })
                .catch(err => console.error("Ошибка загрузки статистики:", err));
        }
    }, [workerNumber]);

    useEffect(() => {
        fetchStats();
    }, [fetchStats]);

    return { stats, fetchStats }; // Теперь мы отдаем функцию fetchStats наружу!
}