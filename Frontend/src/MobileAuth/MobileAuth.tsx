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

    // =======================================================
    // ЗАХИСТ ВІД ПРОСКАЛЬЗУВАННЯ (КРАСИВИЙ ЕКРАН ЗАВАНТАЖЕННЯ)
    // =======================================================
    if (status === 'checking') {
        return (
            <div style={{
                minHeight: '100vh',
                backgroundColor: '#09090b',
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'center',
                alignItems: 'center'
            }}>
                <div style={{ fontSize: '3.5rem', animation: 'spin 1s linear infinite', marginBottom: '20px' }}>⏳</div>
                <div style={{ color: '#a1a1aa', fontSize: '1.2rem', fontFamily: 'system-ui, sans-serif', letterSpacing: '1px', textTransform: 'uppercase' }}>
                    Завантаження...
                </div>
                <style>{`@keyframes spin { 100% { transform: rotate(360deg); } }`}</style>
            </div>
        );
    }

    // =======================================================
    // КРАСИВИЙ ЕКРАН ПОМИЛКИ
    // =======================================================
    if (status === 'error') {
        return (
            <div style={{
                minHeight: '100vh',
                backgroundColor: '#09090b',
                display: 'flex',
                justifyContent: 'center',
                alignItems: 'center',
                padding: '20px'
            }}>
                <div style={{
                    background: '#18181b',
                    padding: '30px',
                    borderRadius: '20px',
                    border: '1px solid #ef4444',
                    textAlign: 'center',
                    width: '100%',
                    maxWidth: '400px',
                    boxShadow: '0 10px 25px rgba(239, 68, 68, 0.15)'
                }}>
                    <div style={{ fontSize: '3rem', marginBottom: '15px' }}>❌</div>
                    <h2 style={{ color: '#ef4444', margin: '0 0 10px 0', fontFamily: 'system-ui, sans-serif' }}>Помилка</h2>
                    <div style={{ color: '#a1a1aa', fontSize: '1.1rem', fontFamily: 'system-ui, sans-serif', lineHeight: '1.5' }}>{message}</div>
                </div>
            </div>
        );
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
                        workerNumber={workerNumber}
                        role={role}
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