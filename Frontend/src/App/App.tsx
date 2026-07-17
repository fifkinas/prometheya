import { BrowserRouter, Routes, Route } from 'react-router-dom';
import TabletApp from '../TabletApp/TabletApp.tsx';
import MobileAuth from '../MobileAuth/MobileAuth.tsx';
import ForemanConfirm from '../TabletApp/components/ForemanConfirm.tsx';
import ReadOnlyShift from '../TabletApp/components/ReadOnlyShift.tsx';
import ForemanDashboardDirect from '../TabletApp/components/ForemanDashboardDirect.tsx';

export default function App() {
    return (
        <BrowserRouter>
            <Routes>
                <Route path="/" element={<TabletApp />} />
                <Route path="/auth" element={<MobileAuth />} />
                <Route path="/foreman-confirm" element={<ForemanConfirm />} />
                <Route path="/read-only-shift/:shiftId" element={<ReadOnlyShift />} />
                <Route path="/foreman-dashboard" element={<ForemanDashboardDirect />} />
            </Routes>
        </BrowserRouter>
    );
}