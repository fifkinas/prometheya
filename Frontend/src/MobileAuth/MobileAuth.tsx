import React, { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import './MobileAuth.scss';

const API_BASE = 'http://192.168.0.109:8000/api/v1/auth';

type ViewState = 'register' | 'login_phone' | 'login_email';

export default function MobileAuth() {
  const [searchParams] = useSearchParams();
  const sessionId = searchParams.get('session');

  const [status, setStatus] = useState<'checking' | 'needs_interaction' | 'success' | 'error'>(sessionId ? 'checking' : 'error');
  const [message, setMessage] = useState(sessionId ? '' : 'Неверный код сессии');
  const [workerNumber, setWorkerNumber] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  const [view, setView] = useState<ViewState>('login_phone');

  const [contactInput, setContactInput] = useState('+380');
  const [formData, setFormData] = useState({ full_name: '', email: '', phone: '+380' });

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
          setMessage(`С возвращением, ${data.worker_name}!`);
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
        setWorkerNumber(data.worker_id);
        setMessage(`Добро пожаловать, ${formData.full_name}!`);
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
        setWorkerNumber(data.worker_id);
        setMessage(`С возвращением, ${data.worker_name}!`);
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

  if (status === 'success') {
    return (
      <div className="mobile-container">
        <h1 className="success-title">Успех!</h1>
        <p className="welcome-text">{message}</p>
        {workerNumber && (
          <div className="number-block">
            <p className="label">Ваш личный номер:</p>
            <div className="huge-number">{workerNumber}</div>
            <p className="sub-label">Запомните его!</p>
          </div>
        )}
        <p className="tablet-hint">Посмотрите на экран планшета.</p>
      </div>
    );
  }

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
              onChange={handleRegisterPhoneChange} // Блокиратор для регистрации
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