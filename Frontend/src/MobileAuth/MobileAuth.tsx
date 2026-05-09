import { useSearchParams } from 'react-router-dom';
import './MobileAuth.scss';

// 🧠 Хуки (Логика)
import { useWorkerAuth } from './hooks/useWorkerAuth';
import { useStats } from './hooks/useStats';
import { useMobilePrint } from './hooks/useMobilePrint';

// 🎨 Компоненты (Интерфейс)
import { AuthForms } from './components/AuthForms';
import { Dashboard } from './components/Dashboard';
import { AdminDashboard } from './components/AdminDashboard'; // Импортируем админку
import { PrintModal } from './components/PrintModal';

export default function MobileAuth() {
    const [searchParams] = useSearchParams();
    const sessionId = searchParams.get('session');

    // 1. Подключаем авторизацию (достаем role)
    const { status, message, workerNumber, workerName, role, isSubmitting, login, register } = useWorkerAuth(sessionId);

    // 2. Подключаем статистику
    const { stats, fetchStats } = useStats(workerNumber);

    // 3. Подключаем печать
    const printLogic = useMobilePrint(workerNumber, fetchStats);

    // Отрисовка состояний загрузки/ошибки
    if (status === 'checking') {
        return <div className="mobile-container">Загрузка...</div>;
    }

    if (status === 'error') {
        return <div className="mobile-container"><div className="error-text">{message}</div></div>;
    }

    // Отрисовка успешного входа
    if (status === 'success') {
        return (
            <div className="mobile-container dashboard-view">

                {/* Модалка печати общая для всех */}
                {printLogic.isPrintModalOpen && (
                    <PrintModal
                        printStep={printLogic.printStep}
                        setPrintStep={printLogic.setPrintStep}
                        setPrintRole={printLogic.setPrintRole}
                        printAmount={printLogic.printAmount}
                        setPrintAmount={printLogic.setPrintAmount}
                        printStartFrom={printLogic.printStartFrom}
                        setPrintStartFrom={printLogic.setPrintStartFrom}
                        printResultMsg={printLogic.printResultMsg}
                        onPrint={printLogic.executePrint}
                        onClose={printLogic.resetAndClose}
                    />
                )}

                {/* УМНОЕ ПЕРЕКЛЮЧЕНИЕ: Админ или Рабочий */}
                {role === 'super_admin' || role === 'sub_admin' ? (
                    <AdminDashboard
                        workerName={workerName}
                        workerNumber={workerNumber} // <-- ДОБАВЛЕНО
                        role={role}                 // <-- ДОБАВЛЕНО
                        onPrintClick={(targetCode) => {
                            printLogic.setTargetWorkerCode(targetCode || null);
                            printLogic.setIsPrintModalOpen(true);
                        }}
                    />
                ) : (
                    <Dashboard
                        workerName={workerName}
                        workerNumber={workerNumber}
                        stats={stats}
                        onPrintClick={() => {
                            printLogic.setTargetWorkerCode(null);
                            printLogic.setIsPrintModalOpen(true);
                        }}
                    />
                )}
            </div>
        );
    }

    // Формы входа по умолчанию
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