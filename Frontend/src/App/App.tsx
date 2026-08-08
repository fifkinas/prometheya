import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import TabletApp from '@/TabletApp/TabletApp.tsx';
import MobileAuth from '@/MobileAuth/MobileAuth.tsx';
import ForemanConfirm from '@/TabletApp/components/ForemanConfirm.tsx';
import ReadOnlyShift from '@/TabletApp/components/ReadOnlyShift.tsx';
import ForemanDashboardDirect from '@/TabletApp/components/ForemanDashboardDirect.tsx';
import DirectorDashboard from '@/TabletApp/components/DirectorDashboard.tsx';
import WarehouseApp from '@/TabletApp/components/WarehouseApp.tsx';
import ShopDashboard from '@/TabletApp/components/ShopDashboard';
import HRDashboardDirect from '@/TabletApp/components/HRDashboardDirect';

export default function App() {
    return (
        <BrowserRouter>
            {/* One <main> for the whole application.
                There was no <main> anywhere, so Lighthouse reported
                landmark-one-main on all nine routes: a screen reader user had no
                way to skip to the primary content and had to listen through the
                header on every screen. It wraps the router rather than each page
                so that <main> can never appear twice on one page, which breaks
                the landmark just as thoroughly as its absence. */}
            <main>
                <Routes>
                    {/* 📱 Home page (phone/desktop) -- profile or registration */}
                    <Route path="/" element={<MobileAuth />} />

                    {/* Redirect from the old link so existing QR codes keep working. */}
                    <Route path="/auth" element={<Navigate to="/" replace />} />

                    {/* 🖥️ Tablet kiosk with the QR code */}
                    <Route path="/tablet" element={<TabletApp />} />

                    {/* The remaining system screens */}
                    <Route path="/foreman-confirm" element={<ForemanConfirm />} />
                    <Route path="/read-only-shift/:shiftId" element={<ReadOnlyShift />} />
                    <Route path="/foreman-dashboard" element={<ForemanDashboardDirect />} />
                    <Route path="/director" element={<DirectorDashboard />} />
                    <Route path="/warehouse" element={<WarehouseApp />} />
                    <Route path="/tv" element={<ShopDashboard />} />
                    <Route path="/hr-dashboard" element={<HRDashboardDirect />} />
                </Routes>
            </main>
        </BrowserRouter>
    );
}
