import React, { useState } from 'react';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/Input';

/**
 * The phone's sign-in form — and only sign-in.
 *
 * A «Новий співробітник? Реєстрація» tab used to live here. It is gone: a
 * phone cannot create an account any more. New hires are entered by whoever is
 * standing next to them, in «Штат» or the foreman's panel, where the system
 * assigns the payroll number. From a phone the only question is «who are you»,
 * and most of the time nobody has to answer it — a live cookie signs the
 * person straight in when they scan the tablet (owner's decision, 19.08.2026).
 *
 * The person who reaches this form is therefore someone whose session has run
 * out, or someone signing in on this phone for the first time.
 */

type ViewState = 'login_phone' | 'login_email';

interface AuthFormsProps {
    isSubmitting: boolean;
    onLogin: (contactInfo: string) => void;
}

export function AuthForms({ isSubmitting, onLogin }: AuthFormsProps) {
    const [view, setView] = useState<ViewState>('login_phone');
    const [contactInput, setContactInput] = useState('+380');

    /**
     * Switching tabs also resets the contact field to the right starting value.
     *
     * This used to be an effect keyed on `view`, which meant React rendered the
     * new tab once with the previous tab's value still in the input before
     * correcting it. Resetting in the handler that caused the switch keeps it
     * to a single render — and the React Compiler flags the effect version.
     */
    const changeView = (next: ViewState) => {
        setView(next);
        if (next === 'login_phone') setContactInput('+380');
        else setContactInput('');
    };

    const formatPhoneNumber = (value: string) => {
        let val = value.replace(/[^\d+]/g, '');
        if (!val.startsWith('+380')) {
            if (val.startsWith('0')) val = '+38' + val;
            else if (val.startsWith('380')) val = '+' + val;
            else val = '+380';
        }
        return val.slice(0, 13);
    };

    const handleLoginSubmit = (e: React.SyntheticEvent) => {
        e.preventDefault();
        onLogin(contactInput.replace(/\s+/g, ''));
    };

    return (
        <div className="w-full flex justify-center animate-fade-in">
            {view === 'login_phone' && (
                <div className="w-full max-w-[380px] flex flex-col gap-8">
                    <h2 className="text-2xl font-semibold text-ink text-center mb-2">
                        Вхід у систему
                    </h2>

                    <form onSubmit={handleLoginSubmit} className="flex flex-col gap-6">
                        <Input
                            label="Номер телефону"
                            type="tel"
                            required
                            disabled={isSubmitting}
                            value={contactInput}
                            onChange={(e) => setContactInput(formatPhoneNumber(e.target.value))}
                        />
                        <Button variant="primary" type="submit" isLoading={isSubmitting}>
                            Увійти
                        </Button>
                    </form>

                    <div className="flex flex-col items-center gap-4 mt-2">
                        <Button
                            variant="ghost"
                            onClick={() => changeView('login_email')}
                            className="text-sm"
                        >
                            Увійти за допомогою email
                        </Button>
                        <div className="w-12 h-[2px] bg-line rounded-full"></div>
                        <p className="max-w-[320px] text-center text-sm text-ink-subtle">
                            Вперше в системі? Зверніться до бригадира — він додасть вас і видасть
                            табельний номер.
                        </p>
                    </div>
                </div>
            )}

            {view === 'login_email' && (
                <div className="w-full max-w-[380px] flex flex-col gap-8">
                    <h2 className="text-2xl font-semibold text-ink text-center mb-2">
                        Вхід через Email
                    </h2>

                    <form onSubmit={handleLoginSubmit} className="flex flex-col gap-6">
                        <Input
                            label="Електронна пошта"
                            type="email"
                            placeholder="mail@example.com"
                            required
                            disabled={isSubmitting}
                            value={contactInput}
                            onChange={(e) => setContactInput(e.target.value)}
                        />
                        <Button variant="primary" type="submit" isLoading={isSubmitting}>
                            Увійти
                        </Button>
                    </form>

                    <div className="flex flex-col items-center mt-2">
                        <Button
                            variant="ghost"
                            onClick={() => changeView('login_phone')}
                            className="text-sm"
                        >
                            Повернутися до телефону
                        </Button>
                    </div>
                </div>
            )}
        </div>
    );
}
