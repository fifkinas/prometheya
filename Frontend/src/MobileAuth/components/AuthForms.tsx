import React, { useState, useEffect } from 'react';

type ViewState = 'register' | 'login_phone' | 'login_email';

interface AuthFormsProps {
    isSubmitting: boolean;
    onLogin: (contactInfo: string) => void;
    onRegister: (fullName: string, email: string, phone: string, role: string) => void;
}

const SPECIALIZATIONS = [
    { value: '', label: '-- Оберіть посаду --' },
    { value: 'handyman', label: 'Різноробочий' },
    { value: 'solderer', label: 'Пайщик' },
    { value: 'welder', label: 'Сварщик' },
    { value: 'packer', label: 'Упаковщик' },
    { value: 'preparator', label: 'Препаратор' },
    { value: 'feeder', label: 'Фідер' },
    { value: 'assembler', label: 'Оператор позиції комплектування' },
    { value: 'student', label: 'Студент' },
    { value: 'trainee', label: 'Стажер' },
];

export function AuthForms({ isSubmitting, onLogin, onRegister }: AuthFormsProps) {
    const [view, setView] = useState<ViewState>('login_phone');
    const [contactInput, setContactInput] = useState('+380');
    const [formData, setFormData] = useState({ full_name: '', email: '', phone: '+380', role: '' });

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
        onRegister(formData.full_name, formData.email.trim(), formData.phone.replace(/\s+/g, ''), formData.role);
    };

    return (
        <div className="registration-view">
            {view === 'login_phone' && (
                <div className="form-wrapper">
                    <h2 className="form-title">Вхід у систему</h2>
                    <form onSubmit={handleLoginSubmit} className="mobile-form">
                        <input
                            className="mobile-input" type="tel" required disabled={isSubmitting}
                            value={contactInput} onChange={(e) => setContactInput(formatPhoneNumber(e.target.value))}
                        />
                        <button className="mobile-submit" type="submit" disabled={isSubmitting}>
                            {isSubmitting ? 'ВХІД...' : 'УВІЙТИ'}
                        </button>
                    </form>
                    <div className="bottom-links">
                        <button type="button" onClick={() => setView('login_email')} className="text-link">Увійти за допомогою Email</button>
                        <div className="divider"></div>
                        <button type="button" onClick={() => setView('register')} className="text-link highlight">Новий співробітник? Реєстрація</button>
                    </div>
                </div>
            )}

            {view === 'login_email' && (
                <div className="form-wrapper">
                    <h2 className="form-title">Вхід через Email</h2>
                    <form onSubmit={handleLoginSubmit} className="mobile-form">
                        <input
                            className="mobile-input" type="email" placeholder="Ваш Email" required disabled={isSubmitting}
                            value={contactInput} onChange={e => setContactInput(e.target.value)}
                        />
                        <button className="mobile-submit" type="submit" disabled={isSubmitting}>УВІЙТИ</button>
                    </form>
                    <div className="bottom-links">
                        <button type="button" onClick={() => setView('login_phone')} className="text-link">Повернутися до телефону</button>
                    </div>
                </div>
            )}

            {view === 'register' && (
                <div className="form-wrapper">
                    <h2 className="form-title">Новий співробітник</h2>
                    <form onSubmit={handleRegisterSubmit} className="mobile-form">
                        <input className="mobile-input" type="text" placeholder="ПІБ" required disabled={isSubmitting} value={formData.full_name} onChange={e => setFormData({...formData, full_name: e.target.value})} />

                        <select className="mobile-input" required disabled={isSubmitting} value={formData.role} onChange={e => setFormData({...formData, role: e.target.value})} style={{ appearance: 'none', cursor: 'pointer' }}>
                            {SPECIALIZATIONS.map(s => <option key={s.value} value={s.value} disabled={s.value === ''}>{s.label}</option>)}
                        </select>

                        <input className="mobile-input" type="email" placeholder="Email" required disabled={isSubmitting} value={formData.email} onChange={e => setFormData({...formData, email: e.target.value})} />
                        <input className="mobile-input" type="tel" required disabled={isSubmitting} value={formData.phone} onChange={e => setFormData({...formData, phone: formatPhoneNumber(e.target.value)})} />

                        <button className="mobile-submit" type="submit" disabled={isSubmitting}>ЗАРЕЄСТРУВАТИСЯ</button>
                    </form>
                    <div className="bottom-links single-link">
                        <div className="divider"></div>
                        <button type="button" onClick={() => setView('login_phone')} className="text-link highlight">Вже реєструвались? Вхід</button>
                    </div>
                </div>
            )}
        </div>
    );
}