export default function ConfirmModal({ modalConfig, setModalConfig, executeCloseShift }: any) {
    if (!modalConfig.show) return null;

    const isOverwrite = modalConfig.type === 'overwrite';

    // 🔥 Кольори підлаштовуються: синій для звичайного збереження, червоний - якщо це перезапис
    const mainColor = isOverwrite ? '#ef4444' : '#3b82f6';

    return (
        // 🔥 ФІКС 1: position: 'fixed' фіксує модалку рівно по центру екрана (камери), а не сторінки.
        // 🔥 ФІКС 2: background без 'backdrop-filter: blur()', щоб не лагало на телефонах.
        <div style={{
            position: 'fixed',
            top: 0,
            left: 0,
            width: '100vw',
            height: '100vh',
            backgroundColor: 'rgba(0, 0, 0, 0.85)',
            display: 'flex',
            justifyContent: 'center',
            alignItems: 'center',
            zIndex: 999999,
            padding: '20px',
            boxSizing: 'border-box'
        }}>
            <div style={{
                backgroundColor: '#18181b',
                border: `2px solid ${mainColor}`,
                borderRadius: '24px',
                padding: '30px 20px',
                width: '100%',
                maxWidth: '400px',
                textAlign: 'center',
                boxShadow: `0 25px 50px -12px rgba(0, 0, 0, 0.8), 0 0 30px ${isOverwrite ? 'rgba(239, 68, 68, 0.2)' : 'rgba(59, 130, 246, 0.2)'}`
            }}>

                {/* Анімація питання */}
                <div style={{ fontSize: '4.5rem', marginBottom: '10px', color: mainColor, fontWeight: '900', textShadow: `0 0 20px ${mainColor}` }}>
                    ?
                </div>

                <h2 style={{ color: mainColor, fontSize: '1.8rem', margin: '0 0 15px 0', textTransform: 'uppercase', fontWeight: '900', letterSpacing: '1px' }}>
                    Підтвердження
                </h2>

                <p style={{ color: '#a1a1aa', fontSize: '1.1rem', marginBottom: '30px', lineHeight: '1.5' }}>
                    {isOverwrite
                        ? 'Ви впевнені, що хочете ПЕРЕЗАПИСАТИ вже збережену зміну?'
                        : 'Ви впевнені, що хочете закрити зміну та відправити звіт керівництву?'}
                </p>

                <div style={{ display: 'flex', flexDirection: 'column', gap: '15px' }}>
                    <button
                        onClick={() => {
                            setModalConfig({ show: false, type: null });
                            executeCloseShift();
                        }}
                        style={{
                            padding: '18px', borderRadius: '16px', border: 'none',
                            background: mainColor,
                            color: '#fff', fontSize: '1.2rem', fontWeight: '900', cursor: 'pointer',
                            textTransform: 'uppercase'
                        }}
                    >
                        Так, відправити
                    </button>

                    <button
                        onClick={() => setModalConfig({ show: false, type: null })}
                        style={{
                            padding: '18px', borderRadius: '16px', border: 'none',
                            background: '#27272a',
                            color: '#fff', fontSize: '1.2rem', fontWeight: '900', cursor: 'pointer',
                            textTransform: 'uppercase'
                        }}
                    >
                        Ні, скасувати
                    </button>
                </div>
            </div>
        </div>
    );
}