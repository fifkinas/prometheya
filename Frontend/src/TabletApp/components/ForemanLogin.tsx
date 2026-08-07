import { useForemanLogin } from '@/TabletApp/components/useForemanLogin';

interface ForemanLoginProps {
    onLogin: (code: string) => void;
    onBack: () => void;
}

export default function ForemanLogin({ onLogin, onBack }: ForemanLoginProps) {
    const { state, actions } = useForemanLogin({ onLogin });

    const handleLocalBack = () => {
        if (state.showTgBinding) {
            actions.hideTgBinding();
        } else {
            onBack();
        }
    };

    if (state.isChecking) {
        return (
            <div className="loader-container">
                <div className="loader-spinner">⏳</div>
                <div className="loader-text">Проверка доступа...</div>
            </div>
        );
    }

    return (
        <div className="screen fade-in-up">
            {state.step === 'INPUT' ? (
                state.showTgBinding ? (
                    <div className="tg-binding-view fade-in-up flex flex-col items-center">
                        <h1 className="screen-title warning-gradient">Внимание!</h1>
                        <p className="tg-help-text">
                            Ваш аккаунт не привязан к Telegram.<br/>Без этого вход невозможен.
                        </p>

                        <div className="industrial-box">
                            <p className="box-label">СКОПИРУЙТЕ КОМАНДУ:</p>
                            <div className="code-block">
                                /start {state.localCode}
                            </div>

                            <a href={`tg://resolve?domain=prometeya_auth_Bot&start=${state.localCode}`} className="btn-primary btn-link mb-30">
                                📱 ОТКРЫТЬ ПРИЛОЖЕНИЕ
                            </a>

                            <a href={`https://telegram.me/prometeya_auth_Bot?start=${state.localCode}`} target="_blank" rel="noopener noreferrer" className="btn-secondary btn-link">
                                🌐 TELEGRAM WEB
                            </a>
                        </div>

                        <button className="btn-secondary mt-[30px] max-w-[350px]" onClick={handleLocalBack}>
                            ← Назад к вводу
                        </button>
                    </div>
                ) : (
                    <div className="input-view fade-in-up flex flex-col items-center">
                        <h1 className="screen-title">Вход для бригадира</h1>

                        <div className="print-settings-group flex flex-col items-center gap-5">
                            <h2 className="settings-label">Табельный номер:</h2>
                            <input
                                className="kiosk-input kiosk-input-small"
                                type="tel"
                                inputMode="numeric"
                                value={state.localCode}
                                onChange={(e) => actions.handleCodeInput(e.target.value)}
                                disabled={state.isLoading}
                                autoFocus
                            />

                            <h2 className="settings-label mt-15">PIN-код (4 цифры):</h2>
                            <input
                                className="kiosk-input kiosk-input-small pin-input"
                                type="password"
                                inputMode="numeric"
                                maxLength={4}
                                value={state.pinCode}
                                onChange={(e) => actions.handlePinInput(e.target.value)}
                                disabled={state.isLoading}
                            />

                            {state.errorMsg && (
                                <div className="error-text mt-15">
                                    {state.errorMsg}
                                </div>
                            )}
                        </div>

                        <button
                            className="btn-primary mt-[30px]"
                            onClick={actions.requestAuth}
                            disabled={state.localCode.length === 0 || state.pinCode.length < 4 || state.isLoading}
                        >
                            {state.isLoading ? 'ПРОВЕРКА...' : 'ВОЙТИ'}
                        </button>

                        <button className="btn-secondary" onClick={handleLocalBack} disabled={state.isLoading}>
                            ← Отмена
                        </button>
                    </div>
                )
            ) : (
                <div className="fade-in-up flex flex-col items-center">
                    <h1 className="screen-title warning-gradient">Подтвердите вход</h1>
                    <p className="tg-help-text">
                        PIN-код верный.<br/>Нажмите кнопку в Telegram для входа.
                    </p>
                    <div className="status-huge-text processing mb-30">Ожидание...</div>

                    <div className="auth-wait-card flex flex-col items-center gap-[15px] max-w-[350px]">
                        <p className="auth-wait-subtext text-center">
                            Бот не прислал сообщение или вы удалили чат?
                        </p>
                        <a href="https://t.me/prometeya_auth_Bot" target="_blank" rel="noopener noreferrer" className="tg-bot-link">
                            <svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor">
                                <path d="M12 0C5.373 0 0 5.373 0 12s5.373 12 12 12 12-5.373 12-12S18.627 0 12 0zm5.894 8.221l-1.97 9.28c-.145.658-.537.818-1.084.508l-3-2.21-1.446 1.394c-.14.18-.357.295-.6.295-.002 0-.003 0-.005 0l.213-3.054 5.56-5.022c.24-.213-.054-.334-.373-.121l-6.869 4.326-2.96-.924c-.64-.203-.658-.64.135-.954l11.566-4.458c.538-.196 1.006.128.832.94z"/>
                            </svg>
                            Открыть Telegram Бота
                        </a>
                    </div>

                    <button className="btn-secondary mt-[30px] max-w-[350px]" onClick={actions.resetToInput}>
                        Отмена
                    </button>
                </div>
            )}
        </div>
    );
}