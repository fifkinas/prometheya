import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Send } from 'lucide-react';

import { authApi } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';
import { Button } from '@/components/ui';
import { botStartLink } from '@/features/auth/telegram';

/** How often the card asks whether the bot has written the chat id. */
export const BOUND_POLL_MS = 5000;

const BOT_LINK_CLASS =
    'inline-flex h-12 items-center justify-center gap-2 rounded-lg border border-line bg-surface-hover px-6 text-base font-semibold text-ink transition-[background-color,border-color,color,transform] duration-200 ease-swift hover:border-line-strong active:scale-[0.98]';

interface TelegramLinkBlockProps {
    /** Whether a chat is bound right now, from the profile answer. */
    bound: boolean;
    /** The chat went with the phone that bound it («СК-35»); the server's word. */
    lostWithPhone?: boolean;
}

const LOST_WITH_PHONE = "Telegram відв'язано разом із телефоном - підключіть знову";

/**
 * «Підключити Telegram» («СК-32», F5, 02.11.2026).
 *
 * This link used to sit on the login screen, earned by a phone number and a live
 * code from the table's screen, and following it bound a chat to the account. So
 * it moved here, behind a session the plant saw today; the route refuses anything
 * else and says why, and that sentence is what shows under the button.
 *
 * A plain anchor rather than `window.open` from the mutation: a popup opened after
 * an await is what a phone's browser blocks, silently.
 *
 * With a chat already bound the link only asks: the bot sends that chat a «Так», so
 * the state cannot flip here until somebody presses it, and the card says so rather
 * than waiting for a change the person may never cause.
 *
 * A phone on its first 2 h is refused («СК-35»), and that refusal is the same
 * sentence in the same place: nothing here decides it ahead of the route.
 */
export default function TelegramLinkBlock({ bound, lostWithPhone }: TelegramLinkBlockProps) {
    const [link, setLink] = useState<{ href: string; replacing: boolean } | null>(null);
    const [error, setError] = useState<string | null>(null);

    const mint = useMutation({
        mutationFn: authApi.getTelegramLink,
        onSuccess: (answer) => {
            setError(null);
            setLink({ href: botStartLink(`lnk_${answer.ticket}`), replacing: bound });
        },
        onError: (e: Error) => {
            setLink(null);
            setError(e.message || "Помилка з'єднання з сервером");
        },
    });

    // The first binding finishes in another app, so the only way back to this
    // screen is to ask. Same key as the modal, so the line above changes with it.
    const waiting = link !== null && !link.replacing && !bound;
    useQuery({
        queryKey: authKeys.myProfile(),
        queryFn: authApi.getProfile,
        enabled: waiting,
        refetchInterval: waiting ? BOUND_POLL_MS : false,
        staleTime: 0,
        gcTime: 0,
    });
    const shown = waiting || link?.replacing === true ? link : null;

    return (
        <div className="flex flex-col items-start gap-2 rounded-md border border-line bg-surface-raised p-4">
            <p className="m-0 text-sm font-semibold text-ink">
                {bound
                    ? 'Telegram підключено.'
                    : lostWithPhone
                      ? LOST_WITH_PHONE
                      : 'Telegram не підключено.'}
            </p>
            <Button
                type="button"
                variant="outline"
                isLoading={mint.isPending}
                onClick={() => mint.mutate()}
            >
                {bound ? 'Підключити інший Telegram' : 'Підключити Telegram'}
            </Button>
            {error && (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {error}
                </p>
            )}
            {shown && (
                <>
                    <a
                        href={shown.href}
                        target="_blank"
                        rel="noopener noreferrer"
                        className={BOT_LINK_CLASS}
                    >
                        <Send size={16} aria-hidden="true" />
                        Відкрити Telegram-бота
                    </a>
                    <p className="m-0 text-xs text-ink-muted">
                        {shown.replacing
                            ? "Посилання діє 10 хвилин і спрацює один раз. Бот спитає дозволу в чаті, підключеному зараз: прив'язка зміниться, коли там натиснуть «Так»."
                            : 'Посилання діє 10 хвилин і спрацює один раз.'}
                    </p>
                </>
            )}
        </div>
    );
}
