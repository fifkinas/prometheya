import React, { useState, useEffect } from 'react';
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

    useEffect(() => {
        if (view === 'login_phone') setContactInput('+380');
        else if (view === 'login_email') setContactInput('');
    }, [view]);

    const formatPhoneNumber = (value: string) => {
        let val = value.replace(/[^\d+]/g, '');
        if (!val.startsWith('+380')) {
            if (val.startsWith('0')) val = '+38' + val;
            else if (val.startsWith('380')) val = '+' + val;
            else val = '+380';
        }
        return val.slice(0, 13);
    };

    const handleLoginSubmit = (e: React.FormEvent) => {
        e.preventDefault();
        onLogin(contactInput.replace(/\s+/g, ''));
    };

    const handleRegisterSubmit = (e: React.FormEvent) => {
        e.preventDefault();
        onRegister(formData.full_name, formData.email.trim(), formData.phone.replace(/\s+/g, ''), 'handyman');
    };

    return (
        <div className="w-full flex flex-col items-center">
            {view === 'login_phone' && (
                <div className="w-full max-w-[360px] flex flex-col items-center gap-6">
                    <h2 className="text-2xl font-black text-white uppercase tracking-wide">Вхід у систему</h2>
                    <form onSubmit={handleLoginSubmit} className="w-full flex flex-col gap-4">
                        <Input
                            label="Номер телефону"
                            type="tel"
                            required
                            disabled={isSubmitting}
                            value={contactInput}
                            onChange={(e) => setContactInput(formatPhoneNumber(e.target.value))}
                        />
                        <Button variant="primary" size="lg" type="submit" isLoading={isSubmitting}>
                            УВІЙТИ
                        </Button>
                    </form>
                    <div className="flex flex-col items-center gap-4 mt-6">
                        <Button variant="ghost" size="sm" onClick={() => setView('login_email')}>
                            Увійти за допомогою Email
                        </Button>
                        <div className="w-10 h-1 rounded-full bg-[#3f3f46]"></div>
                        <Button variant="ghost" size="sm" className="text-[#eab308]" onClick={() => setView('register')}>
                            Новий співробітник? Реєстрація
                        </Button>
                    </div>
                </div>
            )}

            {view === 'login_email' && (
                <div className="w-full max-w-[360px] flex flex-col items-center gap-6">
                    <h2 className="text-2xl font-black text-white uppercase tracking-wide">Вхід через Email</h2>
                    <form onSubmit={handleLoginSubmit} className="w-full flex flex-col gap-4">
                        <Input
                            label="Електронна пошта"
                            type="email"
                            placeholder="mail@example.com"
                            required
                            disabled={isSubmitting}
                            value={contactInput}
                            onChange={e => setContactInput(e.target.value)}
                        />
                        <Button variant="primary" size="lg" type="submit" isLoading={isSubmitting}>
                            УВІЙТИ
                        </Button>
                    </form>
                    <div className="flex flex-col items-center mt-6">
                        <Button variant="ghost" size="sm" onClick={() => setView('login_phone')}>
                            Повернутися до телефону
                        </Button>
                    </div>
                </div>
            )}

            {view === 'register' && (
                <div className="w-full max-w-[360px] flex flex-col items-center gap-6">
                    <h2 className="text-2xl font-black text-white uppercase tracking-wide">Новий співробітник</h2>
                    <form onSubmit={handleRegisterSubmit} className="w-full flex flex-col gap-4">
                        <Input
                            label="ПІБ"
                            type="text"
                            placeholder="Іванов Іван Іванович"
                            required
                            disabled={isSubmitting}
                            value={formData.full_name}
                            onChange={e => setFormData({...formData, full_name: e.target.value})}
                        />
                        <Input
                            label="Електронна пошта"
                            type="email"
                            placeholder="mail@example.com"
                            required
                            disabled={isSubmitting}
                            value={formData.email}
                            onChange={e => setFormData({...formData, email: e.target.value})}
                        />
                        <Input
                            label="Номер телефону"
                            type="tel"
                            required
                            disabled={isSubmitting}
                            value={formData.phone}
                            onChange={e => setFormData({...formData, phone: formatPhoneNumber(e.target.value)})}
                        />
                        <Button variant="primary" size="lg" type="submit" isLoading={isSubmitting} className="mt-2">
                            ЗАРЕЄСТРУВАТИСЯ
                        </Button>
                    </form>
                    <div className="flex flex-col items-center mt-6">
                        <div className="w-10 h-1 rounded-full bg-[#3f3f46] mb-4"></div>
                        <Button variant="ghost" size="sm" className="text-[#eab308]" onClick={() => setView('login_phone')}>
                            Вже реєструвались? Вхід
                        </Button>
                    </div>
                </div>
            )}
        </div>
    );
}