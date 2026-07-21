import { useState, useEffect } from 'react';

const API_BASE = '/api/v1/auth';
type AuthStatus = 'checking' | 'needs_interaction' | 'success' | 'error';

export function useWorkerAuth(sessionId: string | null) {
    const [status, setStatus] = useState<AuthStatus>('checking');
    const [message, setMessage] = useState('');
    const [workerNumber, setWorkerNumber] = useState('');
    const [workerName, setWorkerName] = useState('');
    const [role, setRole] = useState<string>('worker');
    const [specialization, setSpecialization] = useState<string | null>(null);
    const [hasTg, setHasTg] = useState<boolean>(false);
    const [isSubmitting, setIsSubmitting] = useState(false);

    const applyData = (data: any) => {
        setWorkerName(data.worker_name);
        setWorkerNumber(data.worker_id);
        setRole(data.role);
        setSpecialization(data.specialization || null);
        setHasTg(data.has_tg);
    };

    useEffect(() => {
        const safeSessionId = sessionId || '';
        fetch(`${API_BASE}/check?session_id=${safeSessionId}`, { credentials: 'include' })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success') {
                    setStatus('success');
                    applyData(data);
                } else if (data.status === 'not_authorized') {
                    setStatus('needs_interaction');
                } else {
                    setStatus('error');
                    setMessage(data.detail || data.message || 'Помилка сесії');
                }
            })
            .catch(() => { setStatus('error'); setMessage('Помилка зв\'язку з сервером'); });
    }, [sessionId]);

    const login = async (contact_info: string) => {
        setIsSubmitting(true);
        try {
            const res = await fetch(`${API_BASE}/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'include', body: JSON.stringify({ session_id: sessionId || '', contact_info, pin_code: "" }) });
            const data = await res.json();
            if (res.ok && data.status === 'success') { setStatus('success'); applyData(data); }
            else alert(data.detail || data.message || 'Співробітника не знайдено');
        } catch { alert('Помилка сервера'); } finally { setIsSubmitting(false); }
    };

    const register = async (full_name: string, email: string, phone: string) => {
        setIsSubmitting(true);
        try {
            // Відправляємо без зайвих полів, щоб Pydantic не сварився
            const response = await fetch(`${API_BASE}/register`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify({ session_id: sessionId || '', full_name, email, phone })
            });

            // 🔥 Читаємо сирий текст, щоб зловити 500-ті помилки
            const text = await response.text();
            let data;
            try {
                data = JSON.parse(text);
            } catch (e) {
                alert(`🚨 КРИТИЧНА ПОМИЛКА БЕКЕНДА: ${text.substring(0, 100)}`);
                return;
            }

            if (response.ok && data.status === 'success') {
                setStatus('success');
                applyData(data);
            } else {
                // Якщо помилка 422 (Validation Error від FastAPI)
                if (data.detail && Array.isArray(data.detail)) {
                    alert(`❌ Помилка вводу: Перевірте правильність Email та Телефону!`);
                } else {
                    alert(`❌ ${data.detail || data.message || 'Помилка сервера'}`);
                }
            }
        } catch (err) {
            alert('🌐 Не вдалося відправити дані. Перевірте інтернет-зв\'язок.');
        } finally {
            setIsSubmitting(false);
        }
    };

    return { status, message, workerNumber, workerName, role, specialization, hasTg, isSubmitting, login, register };
}