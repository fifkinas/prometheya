import { useSearchParams } from 'react-router-dom';
import './MobileAuth.scss';

// Импортируем наши "мозги" и "лицо"
import { useWorkerAuth } from './hooks/useWorkerAuth';
import { useStats } from './hooks/useStats';
import { AuthForms } from './components/AuthForms';
import { Dashboard } from './components/Dashboard';

export default function MobileAuth() {
  const [searchParams] = useSearchParams();
  const sessionId = searchParams.get('session');

  // Подключаем хук авторизации
  const { status, message, workerNumber, workerName, isSubmitting, login, register } = useWorkerAuth(sessionId);

  // Подключаем хук статистики
  const { stats } = useStats(workerNumber);

  // Рендерим нужный экран в зависимости от статуса
  if (status === 'checking') {
    return <div className="mobile-container">Загрузка...</div>;
  }

  if (status === 'error') {
    return <div className="mobile-container"><div className="error-text">{message}</div></div>;
  }

  if (status === 'success') {
    return (
        <div className="mobile-container">
          <Dashboard
              workerName={workerName}
              workerNumber={workerNumber}
              stats={stats}
              onPrintClick={() => alert('Открытие модального окна печати!')}
          />
        </div>
    );
  }

  return (
      <div className="mobile-container">
        <AuthForms
            isSubmitting={isSubmitting}
            onLogin={login}
            onRegister={register}
        />
      </div>
  );
}