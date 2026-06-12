import { BrowserRouter, Routes, Route } from 'react-router-dom';
import TabletApp from '../TabletApp/TabletApp.tsx';
import MobileAuth from '../MobileAuth/MobileAuth.tsx';
import ForemanConfirm from '../TabletApp/components/ForemanConfirm.tsx'; // 1. Импортируем экран подтверждения

export default function App() {
    return (
        <BrowserRouter>
            <Routes>
                <Route path="/" element={<TabletApp />} />
                <Route path="/auth" element={<MobileAuth />} />
                <Route path="/foreman-confirm" element={<ForemanConfirm />} />
            </Routes>
        </BrowserRouter>
    );
}