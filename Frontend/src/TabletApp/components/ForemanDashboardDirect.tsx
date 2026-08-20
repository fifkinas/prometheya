import { useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import ForemanDashboard from '@/TabletApp/components/ForemanDashboard';
import ForemanLogin from '@/TabletApp/components/ForemanLogin';
import { foremanApi } from '@/api/foreman.api';
import { FullScreenLoader, useConfirm, useToast } from '@/components/ui';
import { authKeys, foremanKeys } from '@/api/queryKeys';

export default function ForemanDashboardDirect() {
    const navigate = useNavigate();
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    // Deliberately NOT useManagementSession: that hook redirects to `/` on any
    // failed check, and this route must render the sign-in form instead — it is
    // the only management login in the app (owner decision D-2).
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

    // A signed-in manager without the second factor cannot fix that by logging
    // in again — they need the bot, not the form.
    const needsTelegram = data?.status !== 'success' && !!data?.detail?.includes('Telegram');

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

        if (!data || data.status === 'success' || !needsTelegram) return;

        handledRef.current = true;

        const reject = async () => {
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
            void navigate('/');
        };

        void reject();
    }, [data, isLoading, isError, needsTelegram, confirm, toast, navigate]);

    if (isLoading) {
        return <FullScreenLoader label="Перевіряємо доступ" />;
    }

    // The kiosk no longer carries the foreman login (owner decision D-2):
    // this route IS the whole foreman flow now, so an anonymous or
    // under-privileged visit gets the sign-in form here instead of a bounce
    // to the worker QR page. The backend decides who may open the panel; it
    // already accepts every management role — re-listing roles here is what
    // once shut the director out of the panel their own dashboard links to.
    if (data && data.status !== 'success' && !needsTelegram) {
        return (
            <ForemanLogin
                onLogin={() => {
                    // The 2FA poll has just set the cookie; re-ask the backend
                    // rather than trusting the client's own state.
                    void queryClient.invalidateQueries({ queryKey: foremanKeys.session() });
                    // The same answer, read app-wide: whoever just signed in
                    // may be holding a password a director issued, and the
                    // gate that says so has no other way to learn about a
                    // login that happened without a page load.
                    void queryClient.invalidateQueries({
                        queryKey: authKeys.managementSession(),
                    });
                }}
                onBack={() => void navigate('/')}
            />
        );
    }

    // A success answer always carries worker_id; the extra check narrows the
    // honest optional type instead of asserting it away.
    if (data?.status !== 'success' || !data.worker_id) {
        return <FullScreenLoader label="Перевіряємо доступ" />;
    }

    return (
        <ForemanDashboard
            foremanCode={data.worker_id}
            permissions={data.permissions ?? []}
            // Back, not out: this is management visiting the foreman panel,
            // and their own session has to survive the trip.
            onLogout={() => navigate(-1)}
            logoutLabel="Назад до панелі керування"
        />
    );
}
