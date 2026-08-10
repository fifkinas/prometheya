import React, { useState } from 'react';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/Input';

type ViewState = 'register' | 'login_phone' | 'login_email';

interface AuthFormsProps {
    isSubmitting: boolean;
    onLogin: (contactInfo: string) => void;
    onRegister: (fullName: string, email: string, phone: string, role: string) => void;
}

export function AuthForms({ isSubmitting, onLogin, onRegister }: AuthFormsProps) {
    const [view, setView] = useState<ViewState>('login_phone');
    const [contactInput, setContactInput] = useState('+380');
    const [formData, setFormData] = useState({ full_name: '', email: '', phone: '+380' });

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
        else if (next === 'login_email') setContactInput('');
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

    const handleRegisterSubmit = (e: React.SyntheticEvent) => {
        e.preventDefault();
        onRegister(
            formData.full_name,
            formData.email.trim(),
            formData.phone.replace(/\s+/g, ''),
            'handyman',
        );
    };

    return (
        <div className="w-full flex justify-center animate-fade-in">
            {view === 'login_phone' && (
                <div className="w-full max-w-[380px] flex flex-col gap-8">
                    <h2 className="text-[1.7rem] font-black text-ink uppercase tracking-widest text-center mb-2">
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
                            УВІЙТИ ЗА ДОПОМОГОЮ EMAIL
                        </Button>
                        <div className="w-12 h-[2px] bg-line rounded-full"></div>
                        <Button
                            variant="ghost"
                            onClick={() => changeView('register')}
                            className="text-sm"
                        >
                            НОВИЙ СПІВРОБІТНИК? РЕЄСТРАЦІЯ
                        </Button>
                    </div>
                </div>
            )}

            {view === 'login_email' && (
                <div className="w-full max-w-[380px] flex flex-col gap-8">
                    <h2 className="text-[1.7rem] font-black text-ink uppercase tracking-widest text-center mb-2">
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
                            ПОВЕРНУТИСЯ ДО ТЕЛЕФОНУ
                        </Button>
                    </div>
                </div>
            )}

            {view === 'register' && (
                <div className="w-full max-w-[380px] flex flex-col gap-8">
                    <h2 className="text-[1.7rem] font-black text-ink uppercase tracking-widest text-center mb-2">
                        Новий співробітник
                    </h2>

                    <form onSubmit={handleRegisterSubmit} className="flex flex-col gap-5">
                        <Input
                            label="ПІБ"
                            type="text"
                            placeholder="Іванов Іван Іванович"
                            required
                            disabled={isSubmitting}
                            value={formData.full_name}
                            onChange={(e) =>
                                setFormData({ ...formData, full_name: e.target.value })
                            }
                        />
                        <Input
                            label="Електронна пошта"
                            type="email"
                            placeholder="mail@example.com"
                            required
                            disabled={isSubmitting}
                            value={formData.email}
                            onChange={(e) => setFormData({ ...formData, email: e.target.value })}
                        />
                        <Input
                            label="Номер телефону"
                            type="tel"
                            required
                            disabled={isSubmitting}
                            value={formData.phone}
                            onChange={(e) =>
                                setFormData({
                                    ...formData,
                                    phone: formatPhoneNumber(e.target.value),
                                })
                            }
                        />
                        <Button
                            variant="primary"
                            type="submit"
                            isLoading={isSubmitting}
                            className="mt-2"
                        >
                            Зареєструватися
                        </Button>
                    </form>

                    <div className="flex flex-col items-center mt-2 gap-4">
                        <div className="w-12 h-[2px] bg-line rounded-full"></div>
                        <Button
                            variant="ghost"
                            onClick={() => changeView('login_phone')}
                            className="text-sm"
                        >
                            ВЖЕ РЕЄСТРУВАЛИСЬ? ВХІД
                        </Button>
                    </div>
                </div>
            )}
        </div>
    );
}
