export default function ConfirmModal({ modalConfig, setModalConfig, executeCloseShift }: any) {
    if (!modalConfig.show) return null;

    return (
        <div style={{
            position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
            backgroundColor: 'rgba(0, 0, 0, 0.85)', backdropFilter: 'blur(8px)',
            display: 'flex', justifyContent: 'center', alignItems: 'center', zIndex: 1000, padding: '20px'
        }}>
            <div className="fade-in-up" style={{
                background: '#18181b', padding: '30px', borderRadius: '24px',
                border: `2px solid ${modalConfig.type === 'overwrite' ? '#f59e0b' : '#3b82f6'}`, maxWidth: '450px', width: '100%', textAlign: 'center',
                boxShadow: `0 20px 50px ${modalConfig.type === 'overwrite' ? 'rgba(245, 158, 11, 0.2)' : 'rgba(59, 130, 246, 0.2)'}`
            }}>
                <div style={{ fontSize: '4rem', marginBottom: '15px' }}>
                    {modalConfig.type === 'overwrite' ? '⚠️' : '❓'}
                </div>
                <h2 style={{ color: modalConfig.type === 'overwrite' ? '#f59e0b' : '#3b82f6', fontSize: '2rem', marginBottom: '15px', textTransform: 'uppercase' }}>
                    {modalConfig.type === 'overwrite' ? 'Увага!' : 'Підтвердження'}
                </h2>
                <p style={{ color: '#a1a1aa', fontSize: '1.2rem', lineHeight: '1.5', marginBottom: '30px' }}>
                    {modalConfig.type === 'overwrite'
                        ? <><b style={{color: '#fff'}}>Звіт за сьогодні ВЖЕ БУВ ВІДПРАВЛЕНИЙ.</b><br/><br/>Бажаєте перезаписати базу та створити Звіт №2 на Google Drive?</>
                        : 'Ви впевнені, що хочете закрити зміну та відправити звіт керівництву?'}
                </p>

                <button onClick={executeCloseShift} style={{ width: '100%', padding: '16px', borderRadius: '12px', border: 'none', background: modalConfig.type === 'overwrite' ? 'linear-gradient(135deg, #f59e0b 0%, #d97706 100%)' : 'linear-gradient(135deg, #3b82f6 0%, #2563eb 100%)', color: '#fff', fontSize: '1.2rem', fontWeight: 'bold', marginBottom: '15px', cursor: 'pointer' }}>
                    {modalConfig.type === 'overwrite' ? 'Так, перезаписати звіт' : 'Так, відправити звіт'}
                </button>
                <button onClick={() => setModalConfig({ show: false, type: 'initial' })} style={{ width: '100%', padding: '16px', borderRadius: '12px', border: '1px solid #3f3f46', background: '#27272a', color: '#fff', fontSize: '1.2rem', fontWeight: 'bold', cursor: 'pointer' }}>
                    Ні, скасувати
                </button>
            </div>
        </div>
    );
}