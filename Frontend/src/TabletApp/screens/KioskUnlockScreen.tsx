import { useState } from 'react';
import { Lock } from 'lucide-react';

import { Button, Card, Input } from '@/components/ui';

interface KioskUnlockScreenProps {
    /** Rejects with the server's own message when the password is wrong. */
    onUnlock: (password: string) => Promise<void>;
}

/**
 * The password that turns a browser into one of the plant's tablets.
 *
 * The LAN gate on the socket keeps the internet out, but inside the plant it
 * admits everything on the wifi: any phone could open /tablet, show a genuine
 * QR code, and print under the payroll number of whoever scanned it. This
 * screen is what the server asks for before it issues a QR at all.
 *
 * Entered once per tablet, by the owner — a worker never sees it, so it is
 * deliberately quiet rather than kiosk-sized: nothing here should read as an
 * instruction to the person standing in front of the wall.
 */
export default function KioskUnlockScreen({ onUnlock }: KioskUnlockScreenProps) {
    const [password, setPassword] = useState<string>('');
    const [errorMsg, setErrorMsg] = useState<string>('');
    const [isLoading, setIsLoading] = useState<boolean>(false);

    const canSubmit = password.length > 0 && !isLoading;

    const submit = async () => {
        setIsLoading(true);
        setErrorMsg('');
        try {
            await onUnlock(password);
            // No success branch: the socket reconnects and the step machine
            // moves the whole screen to the QR.
        } catch (err) {
            setErrorMsg(
                err instanceof Error ? err.message : 'Не вдалося перевірити пароль планшета',
            );
            setPassword('');
        } finally {
            setIsLoading(false);
        }
    };

    return (
        <div className="w-full max-w-[440px] animate-rise">
            <Card padding="lg">
                <div className="mb-5 flex justify-center">
                    <span className="flex h-16 w-16 items-center justify-center rounded-full bg-surface-raised text-accent-text">
                        <Lock size={28} aria-hidden="true" />
                    </span>
                </div>

                <h1 className="mb-2 text-center text-2xl font-semibold tracking-tight text-ink">
                    Планшет заблоковано
                </h1>
                <p className="mb-6 text-center text-base leading-relaxed text-ink-muted">
                    Цей пристрій ще не налаштовано як заводський планшет.
                    <br />
                    Введіть пароль планшета, щоб він показував QR-код для входу.
                </p>

                <form
                    onSubmit={(e) => {
                        e.preventDefault();
                        if (canSubmit) void submit();
                    }}
                    className="flex flex-col gap-5"
                >
                    <Input
                        label="Пароль планшета"
                        type="password"
                        inputSize="lg"
                        maxLength={72}
                        className="text-center tracking-[0.3em]"
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        disabled={isLoading}
                        error={errorMsg || undefined}
                        autoFocus
                    />

                    <Button type="submit" size="xl" disabled={!canSubmit} isLoading={isLoading}>
                        Розблокувати
                    </Button>
                </form>

                <p className="mt-6 text-center text-sm text-ink-subtle">
                    Пароль знає керівництво. Вводиться один раз — далі планшет памʼятає його.
                </p>
            </Card>
        </div>
    );
}
