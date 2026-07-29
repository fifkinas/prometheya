import { useState } from 'react';
import { createPortal } from 'react-dom';
import { directorApi } from '@/api/director.api';

interface WarehouseTabProps {
    materials: any[];
    specs: any[];
    adminCode: string | null;
    loadData: () => void;
}

export default function WarehouseTab({ materials, adminCode, loadData }: WarehouseTabProps) {
    const [txModalOpen, setTxModalOpen] = useState(false);
    const [selectedMaterial, setSelectedMaterial] = useState<any>(null);
    const [txType, setTxType] = useState<'IN' | 'OUT'>('IN');
    const [txAmount, setTxAmount] = useState<string>('');
    const [txComment, setTxComment] = useState<string>('');
    const [isSubmitting, setIsSubmitting] = useState(false);

    // Відкриття модалки
    const openTxModal = (material: any, type: 'IN' | 'OUT') => {
        setSelectedMaterial(material);
        setTxType(type);
        setTxAmount('');
        setTxComment(type === 'IN' ? 'Постачання' : 'Ручна видача в цех');
        setTxModalOpen(true);
    };

    // Обробка транзакції
    const handleTransaction = async () => {
        if (!txAmount || parseFloat(txAmount) <= 0) {
            alert("Введіть коректну кількість!");
            return;
        }

        setIsSubmitting(true);
        try {
            // Якщо це видача, відправляємо від'ємне значення на сервер
            const finalAmount = txType === 'IN' ? parseFloat(txAmount) : -parseFloat(txAmount);

            await directorApi.addTransaction(
                adminCode!,
                selectedMaterial.id,
                finalAmount,
                txType,
                txComment
            );

            setTxModalOpen(false);
            loadData(); // 🔥 Миттєво оновлюємо склад на екрані
        } catch (error: any) {
            alert(`Помилка: ${error.response?.data?.detail || 'Неможливо провести транзакцію'}`);
        } finally {
            setIsSubmitting(false);
        }
    };

    return (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>

            {/* 🔥 МОДАЛКА ТРАНЗАКЦІЙ (Прийом / Видача) */}
            {txModalOpen && selectedMaterial && createPortal(
                <div className="print-modal-overlay" onClick={() => setTxModalOpen(false)}>
                    <div className="print-modal-content" style={{ border: `2px solid ${txType === 'IN' ? '#10b981' : '#ef4444'}`, maxWidth: '400px' }} onClick={e => e.stopPropagation()}>
                        <div style={{ fontSize: '3.5rem', marginBottom: '10px' }}>
                            {txType === 'IN' ? '📥' : '📤'}
                        </div>
                        <h2 className="modal-title" style={{ color: txType === 'IN' ? '#10b981' : '#ef4444' }}>
                            {txType === 'IN' ? 'ПРИЙОМ НА СКЛАД' : 'ВИДАЧА ЗІ СКЛАДУ'}
                        </h2>
                        <p style={{ color: '#fff', fontSize: '1.2rem', fontWeight: 'bold', marginBottom: '20px' }}>
                            {selectedMaterial.name}
                        </p>

                        <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '25px', textAlign: 'left' }}>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '5px' }}>
                                <span style={{ color: '#a1a1aa', fontWeight: 'bold', fontSize: '0.9rem' }}>КІЛЬКІСТЬ ({selectedMaterial.unit}):</span>
                                <input
                                    type="number"
                                    value={txAmount}
                                    onChange={e => setTxAmount(e.target.value)}
                                    placeholder="0.0"
                                    style={{ padding: '15px', borderRadius: '12px', border: '1px solid #3f3f46', background: '#09090b', color: '#fff', fontSize: '1.5rem', fontWeight: '900', outline: 'none', textAlign: 'center' }}
                                />
                            </div>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: '5px' }}>
                                <span style={{ color: '#a1a1aa', fontWeight: 'bold', fontSize: '0.9rem' }}>КОМЕНТАР:</span>
                                <input
                                    type="text"
                                    value={txComment}
                                    onChange={e => setTxComment(e.target.value)}
                                    style={{ padding: '15px', borderRadius: '12px', border: '1px solid #3f3f46', background: '#09090b', color: '#fff', fontSize: '1.1rem', outline: 'none' }}
                                />
                            </div>
                        </div>

                        <button
                            onClick={handleTransaction}
                            disabled={isSubmitting}
                            style={{ background: txType === 'IN' ? '#10b981' : '#ef4444', color: '#fff', width: '100%', padding: '18px', borderRadius: '14px', border: 'none', fontWeight: '900', fontSize: '1.1rem', cursor: isSubmitting ? 'not-allowed' : 'pointer', textTransform: 'uppercase', transition: '0.2s' }}
                        >
                            {isSubmitting ? '⏳ ПРОВЕДЕННЯ...' : 'ПІДТВЕРДИТИ'}
                        </button>

                        <button
                            onClick={() => setTxModalOpen(false)}
                            style={{ marginTop: '15px', width: '100%', background: 'transparent', color: '#71717a', border: 'none', padding: '10px', fontSize: '1rem', fontWeight: 'bold', cursor: 'pointer', textTransform: 'uppercase' }}
                        >
                            СКАСУВАТИ
                        </button>
                    </div>
                </div>,
                document.body
            )}

            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <h2 style={{ fontSize: '1.5rem', fontWeight: '900', margin: 0, color: '#3b82f6', textTransform: 'uppercase' }}>
                    📦 Залишки матеріалів
                </h2>
                <span style={{ color: '#a1a1aa', fontWeight: 'bold' }}>Всього позицій: {materials.length}</span>
            </div>

            {materials.length === 0 ? (
                <div style={{ padding: '40px', textAlign: 'center', background: '#18181b', borderRadius: '20px', border: '1px dashed #27272a' }}>
                    <div style={{ fontSize: '3rem', marginBottom: '10px' }}>🪹</div>
                    <h3 style={{ color: '#fff' }}>Склад порожній</h3>
                    <p style={{ color: '#a1a1aa' }}>Матеріали ще не додано в систему.</p>
                </div>
            ) : (
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))', gap: '20px' }}>
                    {materials.map(mat => (
                        <div key={mat.id} style={{ background: '#18181b', borderRadius: '20px', padding: '25px', border: `1px solid ${mat.current_stock <= 0 ? '#ef4444' : '#27272a'}`, display: 'flex', flexDirection: 'column', gap: '20px', transition: 'transform 0.2s', boxShadow: '0 10px 20px rgba(0,0,0,0.2)' }}>

                            <div>
                                <h3 style={{ margin: '0 0 10px 0', fontSize: '1.3rem', color: '#fff' }}>{mat.name}</h3>
                                <div style={{ display: 'flex', alignItems: 'baseline', gap: '8px' }}>
                                    <span style={{ fontSize: '2.5rem', fontWeight: '900', color: mat.current_stock > 0 ? '#10b981' : '#ef4444', lineHeight: 1 }}>
                                        {mat.current_stock.toFixed(1)}
                                    </span>
                                    <span style={{ color: '#a1a1aa', fontSize: '1.1rem', fontWeight: 'bold' }}>
                                        {mat.unit}
                                    </span>
                                </div>
                                {mat.current_stock <= 0 && (
                                    <div style={{ color: '#ef4444', fontSize: '0.85rem', fontWeight: 'bold', marginTop: '8px', textTransform: 'uppercase' }}>
                                        ⚠️ Матеріал закінчився
                                    </div>
                                )}
                            </div>

                            <div style={{ display: 'flex', gap: '10px', marginTop: 'auto' }}>
                                <button
                                    onClick={() => openTxModal(mat, 'IN')}
                                    style={{ flex: 1, background: 'rgba(16, 185, 129, 0.1)', color: '#10b981', border: '1px solid #10b981', padding: '12px', borderRadius: '12px', fontWeight: '900', cursor: 'pointer', transition: '0.2s', display: 'flex', justifyContent: 'center', alignItems: 'center', gap: '8px' }}
                                >
                                    📥 ПРИЙОМ
                                </button>
                                <button
                                    onClick={() => openTxModal(mat, 'OUT')}
                                    disabled={mat.current_stock <= 0}
                                    style={{ flex: 1, background: mat.current_stock <= 0 ? 'transparent' : 'rgba(239, 68, 68, 0.1)', color: mat.current_stock <= 0 ? '#3f3f46' : '#ef4444', border: `1px solid ${mat.current_stock <= 0 ? '#27272a' : '#ef4444'}`, padding: '12px', borderRadius: '12px', fontWeight: '900', cursor: mat.current_stock <= 0 ? 'not-allowed' : 'pointer', transition: '0.2s', display: 'flex', justifyContent: 'center', alignItems: 'center', gap: '8px' }}
                                >
                                    📤 ВИДАЧА
                                </button>
                            </div>

                        </div>
                    ))}
                </div>
            )}
        </div>
    );
}