import { useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';

import ForemanDashboard from '@/TabletApp/components/ForemanDashboard';
import { foremanApi } from '@/api/foreman.api';
import { FullScreenLoader, useConfirm, useToast } from '@/components/ui';
import { foremanKeys } from '@/api/queryKeys';

export default function ForemanDashboardDirect() {
    const navigate = useNavigate();
    const toast = useToast();
    const confirm = useConfirm();

    const { data, isLoading, isError } = useQuery({
        queryKey: foremanKeys.session(),
        queryFn: () => foremanApi.checkSession(),
        retry: false,
        // A kiosk left open all shift must not cache its way into looking
        // signed in after the cookie has expired.
        staleTime: 0,
        gcTime: 0,
    });

    // Guards a StrictMode double-invoke and a refetch on window focus: without
    // it the Telegram dialog could open twice for a single failed check.
    const handledRef = useRef(false);

    useEffect(() => {
        if (isLoading || handledRef.current) return;

        // A dead network is not a permission problem — say so and go back,
        // rather than leaving the tablet on the loader forever.
        if (isError) {
            handledRef.current = true;
            toast.error("Помилка зв'язку з сервером", 6000);
            void navigate('/');
            return;
        }

        if (!data) return;
        // The backend decides who may open this panel; it already accepts every
        // management role. Re-listing roles here is what shut the director out
        // of the panel their own dashboard links to.
        if (data.status === 'success') return;

        handledRef.current = true;

        const reject = async () => {
            if (data.detail?.includes('Telegram')) {
                const openBot = await confirm({
                    title: "Прив'яжіть Telegram",
                    message:
                        "Панель керівника захищена другим фактором. Відкрийте бота й надішліть /start, щоб завершити прив'язку.",
                    confirmLabel: 'Відкрити бота',
                });
                if (openBot) {
                    window.location.href = 'https://t.me/prometeya_auth_Bot';
                    return;
                }
            } else {
                // Show the real reason from the backend (e.g. «Недійсний токен»)
                // rather than a generic "no access".
                toast.error(data.detail || 'Недостатньо прав', 6000);
            }
            void navigate('/');
        };

        void reject();
    }, [data, isLoading, isError, confirm, toast, navigate]);

    // A success answer always carries worker_id; the extra check narrows the
    // honest optional type instead of asserting it away.
    if (isLoading || data?.status !== 'success' || !data.worker_id) {
        return <FullScreenLoader label="Перевіряємо доступ" />;
    }

    return <ForemanDashboard foremanCode={data.worker_id} onLogout={() => navigate(-1)} />;
}
