import { useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError, announcePromotionPending } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import type { PrintFor } from '@/features/staff/printTargets';
import { TELEGRAM_BOT_URL } from '@/features/auth/telegram';
import { useConfirm, useToast } from '@/components/ui';
import { foremanKeys } from '@/api/queryKeys';
import { UI_SETTINGS_DEFAULTS } from '@/features/auth/hooks/useUiSettings';

/** The limiter's answer: «too many requests from this device», never «signed out». */
const isRateLimited = (error: unknown): boolean =>
    error instanceof ApiError && error.status === 429;

/** A first check refused by the limiter is asked again this many times… */
const RATE_LIMIT_RETRIES = 3;
/** …this far apart, on the loading state, before today's way out. */
const RATE_LIMIT_RETRY_MS = 20_000;

const RATE_LIMIT_TOAST =
    'Сервер просить зачекати: забагато запитів з цього пристрою. Сторінка лишається відкритою — спробуйте за хвилину.';

/**
 * The last good answer the rate-limit toast was shown under (`dataUpdatedAt`).
 * Module-wide on purpose: the panel and «Розподіл» each mount this hook over
 * the one shared query, and the person is told once per refusal spell, not
 * once per hook; the next good answer moves the stamp and re-arms it.
 */
let rateLimitToldFor: number | null = null;

/**
 * Cookie-based management gate. The backend decides; this hook only reads
 * the session's permissions and redirects with the backend's own message.
 * Re-listing roles on the frontend is the bug that once locked the director
 * out of /director — gate on permissions, never on role names.
 *
 * `refusal` is what a signed-in person lacking the right is told as he is
 * sent away, when the screen can say what it needs better than the bare
 * «Недостатньо прав», which names nothing.
 */
export function useManagementSession(requiredPermission?: string, refusal?: string) {
    const navigate = useNavigate();
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const { data, isLoading, isError, error, dataUpdatedAt } = useQuery({
        queryKey: foremanKeys.session(),
        queryFn: () => foremanApi.checkSession(),
        // No retry, except one case (night smoke, FAIL 3): the very first
        // check refused by the limiter has nothing to show yet, so it waits
        // on the loading state and asks again a few times. With an answer
        // already on screen a 429 is not retried — the effect keeps it.
        retry: (failureCount, err) =>
            isRateLimited(err) &&
            failureCount < RATE_LIMIT_RETRIES &&
            queryClient.getQueryData(foremanKeys.session()) === undefined,
        retryDelay: RATE_LIMIT_RETRY_MS,
        // A kiosk left open all shift must not cache its way into looking
        // signed in after the cookie has expired.
        staleTime: 0,
        gcTime: 0,
    });

    const permissions = data?.permissions ?? [];
    const permitted =
        data?.status === 'success' &&
        (!requiredPermission || permissions.includes(requiredPermission));

    // Guards a StrictMode double-invoke and a refetch on window focus.
    const handledRef = useRef(false);

    useEffect(() => {
        if (isLoading || handledRef.current) return;

        // A 429 over a good answer: the person is still signed in, the
        // screen keeps that answer, and nothing consumes the guard — the next
        // check, good or bad, is handled as it always was. A first check that
        // was still refused after its retries has no answer to keep and falls
        // through to the line below, as before.
        if (isError && isRateLimited(error) && data) {
            if (rateLimitToldFor !== dataUpdatedAt) {
                rateLimitToldFor = dataUpdatedAt;
                toast.warning(RATE_LIMIT_TOAST, 8000);
            }
            return;
        }

        if (isError) {
            handledRef.current = true;
            toast.error("Помилка зв'язку з сервером", 6000);
            void navigate('/');
            return;
        }
        if (!data) return;
        if (permitted) return;

        handledRef.current = true;

        // A promotion still waiting for its password or its bot («Х-4»): the
        // promotion screen takes over this page, so nothing is said here and
        // nobody is sent anywhere.
        if (data.code === 'promotion_pending' && data.step) {
            announcePromotionPending({
                step: data.step,
                post: data.post ?? '',
                reset: data.reset ?? false,
            });
            return;
        }

        const reject = async () => {
            if (data.status === 'success') {
                // Authenticated but lacking the permission.
                toast.error(refusal ?? 'Недостатньо прав', 6000);
            } else if (data.detail?.includes('Telegram')) {
                const openBot = await confirm({
                    title: "Прив'яжіть Telegram",
                    message:
                        "Панель керівника захищена другим фактором. Відкрийте бота й надішліть /start, щоб завершити прив'язку.",
                    confirmLabel: 'Відкрити бота',
                });
                if (openBot) {
                    window.location.href = TELEGRAM_BOT_URL;
                    return;
                }
            } else {
                toast.error(data.detail || 'Недостатньо прав', 6000);
            }
            void navigate('/');
        };

        void reject();
    }, [
        data,
        dataUpdatedAt,
        error,
        isLoading,
        isError,
        permitted,
        confirm,
        toast,
        navigate,
        refusal,
    ]);

    return {
        isLoading,
        isReady: permitted,
        workerId: data?.status === 'success' ? data.worker_id : null,
        // The person's own name, from the session itself: the roster the
        // panel used to read it from needs `view_all_logs`, which the order
        // partner («У-1») does not hold.
        fullName: data?.status === 'success' ? (data.full_name ?? '') : '',
        // The sticker series his own post suggests, for the «Я — …» row of
        // «Друк» («Ч-4»). Null when the post is silent or the server older.
        printRole: data?.status === 'success' ? (data.print_role ?? null) : null,
        role: data?.status === 'success' ? data.role : null,
        // The rank of the bundle behind that code, answered by the server
        // («Л-2d», fix 8). The screens used to look the code up in
        // `SYSTEM_ROLE_RANK`, which has no row for the post bundle most of the
        // plant wears, so a foreman read as rank 0 on every gate. `null` when
        // an older server did not answer; `rankOf` falls back to the table.
        rank: data?.status === 'success' ? (data.rank ?? null) : null,
        // The bundle's own name, for the header badge. The local map knows the
        // seven builtins and nothing about a post bundle, whose caption would
        // otherwise be blank — see `bundleLabel`.
        roleLabel: data?.status === 'success' ? (data.role_label ?? null) : null,
        // An outside partner, not staff («У-1»). Absent reads as staff.
        isExternal: data?.status === 'success' ? (data.is_external ?? false) : false,
        permissions,
        // What this session may NOT do, with the server's own sentence for
        // each — see `guards` in the check-session schema.
        guards: data?.status === 'success' ? (data.guards ?? null) : null,
        // How far this session may print for somebody else, as the server
        // worked it out once — the right AND the reach of the post behind it
        // («Л-1»). The panel used to mount «Друк» without it, so the closed
        // default drew the NO_TRADE sentence at the one screen where the
        // programmer and the director may print for the whole plant («Р-1»,
        // 20.09.2026). Silence reads as «nobody», as it does on the tablet.
        printFor:
            data?.status === 'success' ? (data.print_for ?? 'nobody') : ('nobody' as PrintFor),
        // Off the same answer, so the panel's first paint already knows how
        // this person wants their screens to look. Anything deeper in the tree
        // reads `useUiSettings`, which shares this query and cannot navigate.
        uiSettings: data?.ui_settings ?? UI_SETTINGS_DEFAULTS,
        // The control-panel sections the bundle was narrowed to («Р-16»), or
        // null for every one its rights allow.
        sections: data?.status === 'success' ? (data.sections ?? null) : null,
        // The trial question («Р-17»): who may press «Не пройшов стажування»
        // («Груп лідер» and above), and who is asked it unprompted
        // («Груп лідер» and «Керівник зміни» — the badge on «Люди»). Silence
        // reads as no to both, as it does on the tablet.
        mayEndTrial: data?.status === 'success' ? (data.may_end_trial ?? false) : false,
        askedAboutTrials: data?.status === 'success' ? (data.asked_about_trials ?? false) : false,
    };
}
