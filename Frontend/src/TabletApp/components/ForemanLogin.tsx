import { useState } from 'react';

interface ForemanLoginProps {
    onLogin: (code: string) => void;
    onBack: () => void;
}

export default function ForemanLogin({ onLogin, onBack }: ForemanLoginProps) {
    const [localCode, setLocalCode] = useState<string>('');

    const handleInput = (value: string) => {
        const onlyDigits = value.replace(/\D/g, '');
        setLocalCode(onlyDigits);
    };

    return (
        <div className="screen">
            <h1 className="screen-title">Вхід для бригадира</h1>
            <div className="print-settings-group">
                <h2 className="settings-label">Введіть ваш код:</h2>
                <input
                    className="kiosk-input kiosk-input-small"
                    type="password"
                    inputMode="numeric"
                    pattern="[0-9]*"
                    value={localCode}
                    onChange={(e) => handleInput(e.target.value)}
                    autoFocus
                />
            </div>
            <button className="btn-primary" onClick={() => {
                if (localCode.length > 0) onLogin(localCode);
            }}>
                УВІЙТИ
            </button>
            <button className="btn-secondary" onClick={onBack}>
                ← Назад до QR
            </button>
        </div>
    );
}