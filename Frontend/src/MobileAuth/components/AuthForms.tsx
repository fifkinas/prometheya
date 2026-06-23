import React, { useState, useEffect } from 'react';

type ViewState = 'register' | 'login_phone' | 'login_email';

interface AuthFormsProps {
    isSubmitting: boolean;
    onLogin: (contactInfo: string, pinCode: string) => void; // <-- ДОБАВЛЕН pinCode
    onRegister: (fullName: string, email: string, phone: string, pinCode: string) => void; // <-- ДОБАВЛЕН pinCode
}

export function AuthForms({ isSubmitting, onLogin, onRegister }: AuthFormsProps) {
    const [view, setView] = useState<ViewState>('login_phone');
    const [contactInput, setContactInput] = useState('+380');

    // Стейты для PIN-кода
    const [pinInput, setPinInput] = useState('');
    const [formData, setFormData] = useState({ full_name: '', email: '', phone: '+380', pin_code: '' });

    useEffect(() => {
        if (view === 'login_phone') setContactInput('+380');
        else if (view === 'login_email') setContactInput('');

        // Очищаем PIN при смене вкладки
        setPinInput('');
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
        onLogin(contactInput.replace(/\s+/g, ''), pinInput);
    };

    const handleRegisterSubmit = (e: React.FormEvent) => {
        e.preventDefault();
        onRegister(formData.full_name, formData.email.trim(), formData.phone.replace(/\s+/g, ''), formData.pin_code);
    };

    // Стили для красивого отображения PIN-кода
    const pinStyle: React.CSSProperties = {
        letterSpacing: '0.5em',
        textAlign: 'center',
        fontSize: '1.5rem',
        fontWeight: 'bold'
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
                        {/* ПОЛЕ ДЛЯ PIN-КОДА */}
                        <input
                            className="mobile-input" type="password" inputMode="numeric" maxLength={4}
                            placeholder="PIN-код (4 цифри)" required disabled={isSubmitting}
                            style={pinStyle}
                            value={pinInput} onChange={(e) => setPinInput(e.target.value.replace(/\D/g, ''))}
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
                        {/* ПОЛЕ ДЛЯ PIN-КОДА */}
                        <input
                            className="mobile-input" type="password" inputMode="numeric" maxLength={4}
                            placeholder="PIN-код (4 цифри)" required disabled={isSubmitting}
                            style={pinStyle}
                            value={pinInput} onChange={(e) => setPinInput(e.target.value.replace(/\D/g, ''))}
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
                        <input className="mobile-input" type="email" placeholder="Email" required disabled={isSubmitting} value={formData.email} onChange={e => setFormData({...formData, email: e.target.value})} />
                        <input className="mobile-input" type="tel" required disabled={isSubmitting} value={formData.phone} onChange={e => setFormData({...formData, phone: formatPhoneNumber(e.target.value)})} />

                        {/* ПОЛЕ ДЛЯ СОЗДАНИЯ PIN-КОДА */}
                        <input
                            className="mobile-input" type="password" inputMode="numeric" maxLength={4}
                            placeholder="Придумайте PIN-код" required disabled={isSubmitting}
                            style={pinStyle}
                            value={formData.pin_code} onChange={e => setFormData({...formData, pin_code: e.target.value.replace(/\D/g, '')})}
                        />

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