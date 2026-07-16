import { BrowserRouter, Routes, Route } from 'react-router-dom';
import TabletApp from '../TabletApp/TabletApp.tsx';
import MobileAuth from '../MobileAuth/MobileAuth.tsx';
import ForemanConfirm from '../TabletApp/components/ForemanConfirm.tsx';
import ReadOnlyShift from '../TabletApp/components/ReadOnlyShift.tsx';
import ForemanDashboardDirect from '../TabletApp/components/ForemanDashboardDirect.tsx'; // 🔥 Додали імпорт

export default function App() {
    return (
        <BrowserRouter>
            <Routes>
                {/* Головний екран для планшета (вимагає PIN для бригадира) */}
                <Route path="/" element={<TabletApp />} />

                {/* Особистий телефон користувача */}
                <Route path="/auth" element={<MobileAuth />} />

                {/* Підтвердження Telegram */}
                <Route path="/foreman-confirm" element={<ForemanConfirm />} />

                {/* Перегляд чужого звіту з Telegram */}
                <Route path="/read-only-shift/:shiftId" element={<ReadOnlyShift />} />

                {/* 🔥 Прямий вхід у панель з мобілки (без PIN-коду) */}
                <Route path="/foreman-dashboard" element={<ForemanDashboardDirect />} />
            </Routes>
        </BrowserRouter>
    );
}