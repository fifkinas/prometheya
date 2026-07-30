import { useState, useEffect, useCallback } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { directorApi } from '@/api/director.api';

export default function WarehouseApp() {
    const navigate = useNavigate();

    const [isCheckingAuth, setIsCheckingAuth] = useState(true);
    const [adminCode, setAdminCode] = useState<string | null>(null);
    const [workerName, setWorkerName] = useState<string>('');
    const [materials, setMaterials] = useState<any[]>([]);

    // Стейти модалки
    const [txModalOpen, setTxModalOpen] = useState(false);
    const [selectedMaterial, setSelectedMaterial] = useState<any>(null);
    const [txType, setTxType] = useState<'IN' | 'OUT'>('IN');
    const [txAmount, setTxAmount] = useState<string>('');
    const [txComment, setTxComment] = useState<string>('');
    const [isSubmitting, setIsSubmitting] = useState(false);

    // 1. АВТОРИЗАЦІЯ (Пускаємо тільки Керівництво/Бригадирів з Telegram)
    useEffect(() => {
        fetch(`/api/v1/auth/check?t=${Date.now()}`, { credentials: 'include', cache: 'no-store' })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success' && (data.role === 'super_admin' || data.role === 'sub_admin')) {
                    if (!data.has_tg) return window.location.href = "https://t.me/prometeya_auth_Bot";
                    setAdminCode(data.worker_id);
                    setWorkerName(data.worker_name);
                } else {
                    navigate('/');
                }
            })
            .catch(() => navigate('/'))
            .finally(() => setIsCheckingAuth(false));
    }, [navigate]);

    // 2. ЗАВАНТАЖЕННЯ ДАНИХ (Поллінг кожні 10 сек)
    const loadMaterials = useCallback(async () => {
        if (!adminCode) return;
        try {
            const res = await directorApi.getMaterials(adminCode);
            setMaterials(Array.isArray(res) ? res : []);
        } catch (error) {
            console.error("Помилка завантаження складу");
        }
    }, [adminCode]);

    useEffect(() => {
        if (adminCode) {
            loadMaterials();
            const interval = setInterval(loadMaterials, 10000);
            return () => clearInterval(interval);
        }
    }, [adminCode, loadMaterials]);

    // 3. ЕКШЕНИ
    const handleLogout = async () => {
        if (window.confirm("🚪 Вийти з панелі Складу?")) {
            await fetch('/api/v1/auth/logout', { method: 'POST', credentials: 'include' });
            window.location.href = '/';
        }
    };

    const openTxModal = (material: any, type: 'IN' | 'OUT') => {
        setSelectedMaterial(material);
        setTxType(type);
        setTxAmount('');
        setTxComment(type === 'IN' ? 'Постачання (Прийняв)' : 'Видача в цех');
        setTxModalOpen(true);
    };

    const handleTransaction = async () => {
        if (!txAmount || parseFloat(txAmount) <= 0) return alert("Введіть коректну кількість!");
        setIsSubmitting(true);
        try {
            const finalAmount = txType === 'IN' ? parseFloat(txAmount) : -parseFloat(txAmount);
            await directorApi.addTransaction(adminCode!, selectedMaterial.id, finalAmount, txType, txComment);
            setTxModalOpen(false);
            loadMaterials(); // Миттєве оновлення
        } catch (error: any) {
            alert(`Помилка: ${error.response?.data?.detail || 'Відмова системи'}`);
        } finally {
            setIsSubmitting(false);
        }
    };

    // 4. РЕНДЕР
    if (isCheckingAuth) return <div className="full-screen-loader"><div className="loader-spinner">⏳</div></div>;

    return (
        <div style={{ minHeight: '100vh', backgroundColor: '#09090b', color: '#fff', padding: '30px', display: 'flex', flexDirection: 'column', alignItems: 'center', boxSizing: 'border-box' }}>

            {/* МОДАЛКА ТРАНЗАКЦІЙ */}
            {txModalOpen && selectedMaterial && createPortal(
                <div className="print-modal-overlay" onClick={() => !isSubmitting && setTxModalOpen(false)}>
                    <div className="print-modal-content" style={{ borderRadius: '20px', border: `2px solid ${txType === 'IN' ? '#10b981' : '#ef4444'}`, maxWidth: '450px', padding: '35px' }} onClick={e => e.stopPropagation()}>
                        <div style={{ fontSize: '4rem', marginBottom: '10px' }}>{txType === 'IN' ? '📥' : '📤'}</div>
                        <h2 style={{ color: txType === 'IN' ? '#10b981' : '#ef4444', margin: '0 0 10px 0', fontSize: '1.8rem', textTransform: 'uppercase' }}>
                            {txType === 'IN' ? 'ПРИЙОМ НА СКЛАД' : 'ВИДАЧА В ЦЕХ'}
                        </h2>
                        <p style={{ color: '#a1a1aa', fontSize: '1.2rem', margin: '0 0 25px 0', fontWeight: 'bold' }}>{selectedMaterial.name}</p>

                        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px', marginBottom: '30px', textAlign: 'left' }}>
                            <div style={{ background: '#18181b', padding: '15px', borderRadius: '14px', border: '1px solid #3f3f46' }}>
                                <div style={{ color: '#71717a', fontSize: '0.9rem', marginBottom: '8px', textTransform: 'uppercase', fontWeight: 'bold' }}>Кількість ({selectedMaterial.unit})</div>
                                <input type="number" value={txAmount} onChange={e => setTxAmount(e.target.value)} placeholder="0.0" style={{ width: '100%', background: 'transparent', border: 'none', color: '#fff', fontSize: '3rem', fontWeight: '900', textAlign: 'center', outline: 'none' }} />
                            </div>
                            <div style={{ background: '#18181b', padding: '15px', borderRadius: '14px', border: '1px solid #3f3f46' }}>
                                <div style={{ color: '#71717a', fontSize: '0.9rem', marginBottom: '8px', textTransform: 'uppercase', fontWeight: 'bold' }}>Коментар / Кому</div>
                                <input type="text" value={txComment} onChange={e => setTxComment(e.target.value)} style={{ width: '100%', background: 'transparent', border: 'none', color: '#fff', fontSize: '1.2rem', outline: 'none' }} />
                            </div>
                        </div>

                        <button onClick={handleTransaction} disabled={isSubmitting} style={{ background: txType === 'IN' ? '#10b981' : '#ef4444', color: '#000', width: '100%', padding: '20px', borderRadius: '14px', border: 'none', fontWeight: '900', fontSize: '1.2rem', cursor: isSubmitting ? 'not-allowed' : 'pointer', textTransform: 'uppercase', boxShadow: `0 10px 25px rgba(${txType === 'IN' ? '16, 185, 129' : '239, 68, 68'}, 0.2)` }}>
                            {isSubmitting ? 'ОБРОБКА...' : 'ПІДТВЕРДИТИ'}
                        </button>
                    </div>
                </div>, document.body
            )}

            {/* ШАПКА */}
            <div style={{ width: '100%', maxWidth: '1200px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '40px', background: '#18181b', padding: '20px 30px', borderRadius: '20px', border: '1px solid #27272a', boxSizing: 'border-box' }}>
                <div>
                    <h1 style={{ fontSize: '2.2rem', color: '#3b82f6', margin: '0 0 5px 0', textTransform: 'uppercase', fontWeight: '900', letterSpacing: '1px' }}>📦 ТЕРМІНАЛ КОМІРНИКА</h1>
                    <div style={{ color: '#a1a1aa', fontSize: '1.1rem', fontWeight: 'bold' }}>Відповідальний: <span style={{ color: '#fff' }}>{workerName}</span></div>
                </div>
                <div style={{ display: 'flex', gap: '15px' }}>
                    <button onClick={() => navigate('/director')} style={{ background: 'transparent', color: '#a1a1aa', border: '2px solid #3f3f46', padding: '15px 25px', borderRadius: '14px', fontWeight: '900', cursor: 'pointer', fontSize: '1.1rem', textTransform: 'uppercase' }}>⬅ В Центр</button>
                    <button onClick={handleLogout} style={{ background: 'rgba(239, 68, 68, 0.1)', color: '#ef4444', border: '2px solid #ef4444', padding: '15px 25px', borderRadius: '14px', fontWeight: '900', cursor: 'pointer', fontSize: '1.1rem', textTransform: 'uppercase' }}>🚪 Вийти</button>
                </div>
            </div>

            {/* ГРІД МАТЕРІАЛІВ */}
            <div style={{ width: '100%', maxWidth: '1200px' }}>
                {materials.length === 0 ? (
                    <div style={{ padding: '80px', textAlign: 'center', background: '#18181b', borderRadius: '24px', border: '2px dashed #3f3f46' }}>
                        <div style={{ fontSize: '5rem', marginBottom: '15px' }}>🪹</div>
                        <h2 style={{ color: '#fff', fontSize: '2rem' }}>Склад порожній</h2>
                        <p style={{ color: '#a1a1aa', fontSize: '1.2rem' }}>Керівництво ще не додало номенклатуру матеріалів.</p>
                    </div>
                ) : (
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(350px, 1fr))', gap: '25px' }}>
                        {materials.map(mat => {
                            const isOut = mat.current_stock <= 0;
                            return (
                                <div key={mat.id} style={{ background: '#121214', border: `2px solid ${isOut ? 'rgba(239, 68, 68, 0.4)' : '#27272a'}`, borderRadius: '24px', padding: '30px', display: 'flex', flexDirection: 'column', justifyContent: 'space-between', boxShadow: '0 15px 35px rgba(0,0,0,0.3)' }}>

                                    <div style={{ marginBottom: '25px' }}>
                                        <h3 style={{ margin: '0 0 15px 0', fontSize: '1.5rem', color: '#e4e4e7', fontWeight: '900', lineHeight: '1.3' }}>{mat.name}</h3>
                                        <div style={{ display: 'flex', alignItems: 'baseline', gap: '10px' }}>
                                            <span style={{ fontSize: '3.5rem', fontWeight: '900', color: isOut ? '#ef4444' : '#10b981', letterSpacing: '-2px', lineHeight: '1' }}>
                                                {mat.current_stock.toFixed(1)}
                                            </span>
                                            <span style={{ color: '#71717a', fontSize: '1.2rem', fontWeight: 'bold' }}>{mat.unit}</span>
                                        </div>
                                    </div>

                                    <div style={{ display: 'flex', gap: '12px' }}>
                                        <button onClick={() => openTxModal(mat, 'IN')} style={{ flex: 1, background: '#18181b', color: '#10b981', border: '2px solid #10b981', padding: '16px', borderRadius: '14px', fontWeight: '900', cursor: 'pointer', fontSize: '1.1rem', textTransform: 'uppercase', transition: 'all 0.2s' }}>
                                            📥 ПРИЙНЯТИ
                                        </button>
                                        <button onClick={() => openTxModal(mat, 'OUT')} disabled={isOut} style={{ flex: 1, background: isOut ? 'transparent' : '#18181b', color: isOut ? '#3f3f46' : '#ef4444', border: `2px solid ${isOut ? '#27272a' : '#ef4444'}`, padding: '16px', borderRadius: '14px', fontWeight: '900', cursor: isOut ? 'not-allowed' : 'pointer', fontSize: '1.1rem', textTransform: 'uppercase', transition: 'all 0.2s' }}>
                                            📤 ВИДАТИ
                                        </button>
                                    </div>

                                </div>
                            );
                        })}
                    </div>
                )}
            </div>
        </div>
    );
}