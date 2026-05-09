import React, { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import './MobileAuth.scss';

const API_BASE = '/api/v1/auth';
const STATS_API_BASE = '/api/v1/stats'; // НОВОЕ: Путь к нашей статистике

type ViewState = 'register' | 'login_phone' | 'login_email';

export default function MobileAuth() {
  const [searchParams] = useSearchParams();
  const sessionId = searchParams.get('session');

  const [status, setStatus] = useState<'checking' | 'needs_interaction' | 'success' | 'error'>(sessionId ? 'checking' : 'error');
  const [message, setMessage] = useState(sessionId ? '' : 'Неверный код сессии');

  const [workerNumber, setWorkerNumber] = useState('');
  const [workerName, setWorkerName] = useState(''); // НОВОЕ: Храним имя для дашборда
  const [stats, setStats] = useState<any>(null);    // НОВОЕ: Храним статистику

  const [isSubmitting, setIsSubmitting] = useState(false);
  const [view, setView] = useState<ViewState>('login_phone');

  const [contactInput, setContactInput] = useState('+380');
  const [formData, setFormData] = useState({ full_name: '', email: '', phone: '+380' });

  // ========================================================
  // МАГИЯ СТАТИСТИКИ: Скачиваем данные, как только узнали номер
  // ========================================================
  useEffect(() => {
    if (workerNumber) {
      fetch(`${STATS_API_BASE}/${workerNumber}`, {
        headers: {
          'admin-code': workerNumber // <-- ТВОЙ КЛЮЧ БЕЗОПАСНОСТИ ИЗ security.py!
        }
      })
          .then(res => res.json())
          .then(data => {
            if (data.status === 'success') {
              setStats(data.data);
            }
          })
          .catch(err => console.error("Ошибка загрузки статистики:", err));
    }
  }, [workerNumber]);

  useEffect(() => {
    if (view === 'login_phone') setContactInput('+380');
    else if (view === 'login_email') setContactInput('');
  }, [view]);

  const formatPhoneNumber = (value: string) => {
    let val = value.replace(/[^\d+]/g, '');

    if (!val.startsWith('+380')) {
      if (val.startsWith('0')) val = '+38' + val;
      else if (val.startsWith('380')) val = '+' + val;
      else val = '+380';
    }

    return val.slice(0, 13);
  }

  const handleLoginPhoneChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setContactInput(formatPhoneNumber(e.target.value));
  };

  const handleRegisterPhoneChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setFormData({ ...formData, phone: formatPhoneNumber(e.target.value) });
  };

  useEffect(() => {
    if (!sessionId) return;
    fetch(`${API_BASE}/check?session_id=${sessionId}`, { credentials: 'include' })
        .then(res => res.json())
        .then(data => {
          if (data.status === 'success') {
            setStatus('success');
            setWorkerName(data.worker_name);
            setWorkerNumber(data.worker_id); // Запускает скачивание статистики!
          } else if (data.status === 'not_authorized') {
            setStatus('needs_interaction');
          } else {
            setStatus('error');
            setMessage(data.message || 'Ошибка сессии');
          }
        })
        .catch(() => {
          setStatus('error');
          setMessage('Ошибка связи с сервером');
        });
  }, [sessionId]);

  const handleRegisterSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsSubmitting(true);
    try {
      const response = await fetch(`${API_BASE}/register`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({
          session_id: sessionId,
          full_name: formData.full_name,
          email: formData.email.trim(),
          phone: formData.phone.replace(/\s+/g, '')
        })
      });
      const data = await response.json();
      if (data.status === 'success') {
        setStatus('success');
        setWorkerName(formData.full_name);
        setWorkerNumber(data.worker_id);
      } else {
        alert(data.message || 'Ошибка сервера');
      }
    } catch {
      alert('Не удалось отправить данные');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsSubmitting(true);
    try {
      const response = await fetch(`${API_BASE}/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({
          session_id: sessionId,
          contact_info: contactInput.replace(/\s+/g, '')
        })
      });
      const data = await response.json();
      if (data.status === 'success') {
        setStatus('success');
        setWorkerName(data.worker_name);
        setWorkerNumber(data.worker_id);
      } else {
        alert(data.message || 'Сотрудник не найден. Проверьте данные.');
      }
    } catch {
      alert('Ошибка связи с сервером');
    } finally {
      setIsSubmitting(false);
    }
  };

  if (status === 'checking') return <div className="mobile-container">Загрузка...</div>;
  if (status === 'error') return <div className="mobile-container"><div className="error-text">{message}</div></div>;

  // ========================================================
  // ЛИЧНЫЙ КАБИНЕТ (ДАШБОРД РАБОЧЕГО)
  // ========================================================
  if (status === 'success') {
    return (
        <div className="mobile-container dashboard-view">
          <div className="dashboard-header">
            <p className="welcome-subtext">Особистий кабінет</p>
            <h1 className="worker-name">{workerName}</h1>
            <div className="code-badge">ID: {workerNumber}</div>
          </div>

          <div className="stats-container">
            <div className="stat-card main-stat">
              <span className="stat-label">Сьогодні надруковано</span>
              <div className="stat-value-row">
                <span className="stat-number">{stats?.today || '-'}</span>

                {/* Зеленый или красный процент за сегодня */}
                {stats?.trends?.vs_last_active !== null && stats?.trends?.vs_last_active !== undefined && (
                    <span className={`trend-badge ${stats.trends.vs_last_active > 0 ? 'positive' : 'negative'}`}>
                  {stats.trends.vs_last_active > 0 ? '↑' : '↓'} {Math.abs(stats.trends.vs_last_active)}%
                </span>
                )}
              </div>
            </div>

            <div className="stats-row">
              <div className="stat-card">
                <span className="stat-label">Вчора</span>
                <span className="stat-number small">{stats?.last_active || '-'}</span>
              </div>

              <div className="stat-card">
                <span className="stat-label">Середнє (тиждень)</span>
                <div className="stat-value-row">
                  <span className="stat-number small">{stats?.week_avg || '-'}</span>

                  {stats?.trends?.vs_week_avg !== null && stats?.trends?.vs_week_avg !== undefined && (
                      <span className={`trend-badge ${stats.trends.vs_week_avg > 0 ? 'positive' : 'negative'}`}>
                    {stats.trends.vs_week_avg > 0 ? '↑' : '↓'} {Math.abs(stats.trends.vs_week_avg)}%
                  </span>
                  )}
                </div>
              </div>
            </div>
          </div>

          {/* Кнопка для Этапа 3 (Печать с телефона) */}
          <button
              className="print-now-btn"
              onClick={() => alert('Тут будет открываться экран выбора Пайщик/Сварщик!')}
          >
            РОЗДРУКУВАТИ ЗАРАЗ
          </button>
        </div>
    );
  }

  // ========================================================
  // ЭКРАНЫ АВТОРИЗАЦИИ
  // ========================================================
  return (
      <div className="mobile-container registration-view">
        {view === 'login_phone' && (
            <div className="form-wrapper">
              <h2 className="form-title">Вхід у систему</h2>
              <form onSubmit={handleLoginSubmit} className="mobile-form">
                <input
                    className="mobile-input"
                    type="tel"
                    required
                    disabled={isSubmitting}
                    value={contactInput}
                    onChange={handleLoginPhoneChange}
                />
                <button className="mobile-submit" type="submit" disabled={isSubmitting}>
                  {isSubmitting ? 'ВХОД...' : 'ВОЙТИ'}
                </button>
              </form>
              <div className="bottom-links">
                <button type="button" onClick={() => setView('login_email')} className="text-link">Увійти за допомогою Email</button>
                <div className="divider"></div>
                <button type="button" onClick={() => setView('register')} className="text-link highlight">Новий співробітник? Реєстрація</button>
              </div>
            </div>
        )}

        {view === 'login_email' && (
            <div className="form-wrapper">
              <h2 className="form-title">Вхід через Email</h2>
              <form onSubmit={handleLoginSubmit} className="mobile-form">
                <input
                    className="mobile-input"
                    type="email"
                    placeholder="Ваш Email"
                    required
                    disabled={isSubmitting}
                    value={contactInput}
                    onChange={e => setContactInput(e.target.value)}
                />
                <button className="mobile-submit" type="submit" disabled={isSubmitting}>
                  {isSubmitting ? 'ВХОД...' : 'ВОЙТИ'}
                </button>
              </form>
              <div className="bottom-links">
                <button type="button" onClick={() => setView('login_phone')} className="text-link">Повернутися до телефону</button>
              </div>
            </div>
        )}

        {view === 'register' && (
            <div className="form-wrapper">
              <h2 className="form-title">Новый сотрудник</h2>
              <form onSubmit={handleRegisterSubmit} className="mobile-form">
                <input
                    className="mobile-input"
                    type="text"
                    placeholder="ФИО (Иванов И.И.)"
                    required
                    disabled={isSubmitting}
                    value={formData.full_name}
                    onChange={e => setFormData({...formData, full_name: e.target.value})}
                />
                <input
                    className="mobile-input"
                    type="email"
                    placeholder="Email"
                    required
                    disabled={isSubmitting}
                    value={formData.email}
                    onChange={e => setFormData({...formData, email: e.target.value})}
                />
                <input
                    className="mobile-input"
                    type="tel"
                    required
                    disabled={isSubmitting}
                    value={formData.phone}
                    onChange={handleRegisterPhoneChange}
                />
                <button className="mobile-submit" type="submit" disabled={isSubmitting}>
                  {isSubmitting ? 'ОТПРАВКА...' : 'ЗАРЕГИСТРИРОВАТЬСЯ'}
                </button>
              </form>
              <div className="bottom-links single-link">
                <div className="divider"></div>
                <button type="button" onClick={() => setView('login_phone')} className="text-link highlight">Вже реєстровався? Повернутися до входу</button>
              </div>
            </div>
        )}
      </div>
  );
}