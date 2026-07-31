import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { createPortal } from 'react-dom';
import { directorApi } from '@/api/director.api';
import type { Material } from '@/api/director.api';
import { useWarehouseStore } from '@/store/useWarehouseStore';
import { useAuthStore } from '@/store/useAuthStore';
import '@/TabletApp/components/DirectorDashboard.scss'; // 🔥 Підключаємо корпоративні стилі

export default function WarehouseApp() {
    const queryClient = useQueryClient();
    const { workerCode: adminCode } = useAuthStore();

    const {
        searchQuery, setSearchQuery,
        isModalOpen, selectedMaterialId, selectedMaterialName, transactionType,
        openTransactionModal, closeModal
    } = useWarehouseStore();

    const [amount, setAmount] = useState<string>('');
    const [comment, setComment] = useState<string>('');
    const [targetForemanId, setTargetForemanId] = useState<string>('');

    const { data: materials, isLoading: isMaterialsLoading } = useQuery<Material[]>({
        queryKey: ['materials', adminCode],
        queryFn: () => directorApi.getMaterials(adminCode!),
        enabled: !!adminCode
    });

    const { data: foremenList } = useQuery({
        queryKey: ['foremen_list', adminCode],
        queryFn: async () => {
            const res = await fetch('/api/v1/admin/leaderboard', { headers: { 'admin-code': adminCode! } });
            const json = await res.json();
            return json.data?.filter((w: any) => w.system_role === 'sub_admin' || w.system_role === 'shift_supervisor') || [];
        },
        enabled: !!adminCode
    });

    const handleCloseModal = () => {
        closeModal();
        setAmount('');
        setComment('');
        setTargetForemanId('');
    };

    const transactionMutation = useMutation({
        mutationFn: () => directorApi.addTransaction(
            adminCode!,
            selectedMaterialId!,
            Number(amount),
            transactionType!,
            comment || (transactionType === 'IN' ? 'Ручне поповнення' : 'Видача в цех'),
            targetForemanId ? Number(targetForemanId) : undefined
        ),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['materials'] });
            handleCloseModal();
        }
    });

    const filteredMaterials = materials?.filter(m =>
        m.name.toLowerCase().includes(searchQuery.toLowerCase())
    );

    if (isMaterialsLoading) {
        return <div className="full-screen-loader"><div className="loader-spinner">⏳</div></div>;
    }

    return (
        <div className="director-container">
            <header className="director-header">
                <div className="title-block">
                    <h1>СКЛАД 2.0</h1>
                    <span style={{ color: 'var(--dir-text-secondary)', fontSize: '0.9rem', fontWeight: 'bold', textTransform: 'uppercase' }}>
                        Управління залишками та транзакціями
                    </span>
                </div>
                <input
                    type="text"
                    placeholder="🔍 Пошук матеріалів..."
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    className="modal-input"
                    style={{ maxWidth: '300px' }}
                />
            </header>

            <div className="metrics-grid">
                {filteredMaterials?.map((mat) => {
                    const isOut = mat.current_stock <= 0;
                    return (
                        <div key={mat.id} className="panel" style={{ display: 'flex', flexDirection: 'column', gap: '15px', padding: '20px', borderColor: isOut ? 'rgba(239, 68, 68, 0.4)' : 'var(--dir-border-subtle)' }}>
                            <h3 style={{ margin: 0, fontSize: '1.2rem', color: 'var(--dir-text-primary)', fontWeight: '900' }}>{mat.name}</h3>
                            <div style={{ display: 'flex', alignItems: 'baseline', gap: '6px' }}>
                                <span style={{ fontSize: '3rem', fontWeight: '900', color: isOut ? 'var(--error)' : 'var(--dir-text-primary)' }}>
                                    {mat.current_stock.toFixed(1)}
                                </span>
                                <span style={{ color: 'var(--dir-text-secondary)', fontWeight: 'bold' }}>{mat.unit}</span>
                            </div>
                            <div style={{ display: 'flex', gap: '10px', marginTop: 'auto' }}>
                                <button
                                    onClick={() => openTransactionModal(mat.id, mat.name, 'IN')}
                                    className="action-btn"
                                    style={{ flex: 1, background: '#10b981', color: '#000' }}
                                >
                                    + Прихід
                                </button>
                                <button
                                    onClick={() => openTransactionModal(mat.id, mat.name, 'OUT')}
                                    disabled={isOut}
                                    className="action-btn"
                                    style={{ flex: 1, background: isOut ? 'var(--dir-border-strong)' : '#ef4444', color: isOut ? '#a1a1aa' : '#fff' }}
                                >
                                    - Видача
                                </button>
                            </div>
                        </div>
                    );
                })}
            </div>

            {/* 🔥 МОДАЛКА З ПОРТАЛОМ ДЛЯ ІДЕАЛЬНОГО РЕНДЕРУ */}
            {isModalOpen && createPortal(
                <div className="modal-overlay" onClick={handleCloseModal}>
                    <div className="modal-content" style={{ border: `2px solid ${transactionType === 'IN' ? '#10b981' : '#ef4444'}` }} onClick={e => e.stopPropagation()}>
                        <h2 className="modal-title" style={{ color: transactionType === 'IN' ? '#10b981' : '#ef4444', margin: '0 0 15px 0' }}>
                            {transactionType === 'IN' ? '📥 Оприбуткування' : '📤 Видача зі складу'}
                        </h2>
                        <p style={{ color: 'var(--dir-text-secondary)', fontWeight: 'bold', marginBottom: '20px', fontSize: '1.1rem' }}>
                            {selectedMaterialName}
                        </p>

                        <span className="modal-label">Кількість:</span>
                        <input
                            type="number"
                            value={amount}
                            onChange={(e) => setAmount(e.target.value)}
                            placeholder="Наприклад: 100"
                            className="modal-input"
                            style={{ fontSize: '1.5rem', textAlign: 'center', marginBottom: '15px' }}
                            autoFocus
                        />

                        {transactionType === 'OUT' && (
                            <>
                                <span className="modal-label">Кому видаємо? (Telegram запит):</span>
                                <select
                                    value={targetForemanId}
                                    onChange={(e) => setTargetForemanId(e.target.value)}
                                    className="modal-input"
                                    style={{ marginBottom: '15px' }}
                                >
                                    <option value="">Не обрано (Без підтвердження)</option>
                                    {foremenList?.map((f: any) => (
                                        <option key={f.id} value={f.id}>{f.full_name}</option>
                                    ))}
                                </select>
                            </>
                        )}

                        <span className="modal-label">Коментар (необов'язково):</span>
                        <input
                            type="text"
                            value={comment}
                            onChange={(e) => setComment(e.target.value)}
                            placeholder="Хто привіз / Кому видано..."
                            className="modal-input"
                            style={{ marginBottom: '25px' }}
                        />

                        <div style={{ display: 'flex', gap: '10px' }}>
                            <button
                                onClick={handleCloseModal}
                                className="action-btn"
                                style={{ flex: 1, background: 'transparent', border: '1px solid var(--dir-text-secondary)', color: 'var(--dir-text-secondary)' }}
                            >
                                Скасувати
                            </button>
                            <button
                                onClick={() => transactionMutation.mutate()}
                                disabled={!amount || transactionMutation.isPending}
                                className="action-btn"
                                style={{ flex: 1, background: transactionType === 'IN' ? '#10b981' : '#ef4444', color: transactionType === 'IN' ? '#000' : '#fff' }}
                            >
                                {transactionMutation.isPending ? '⏳...' : 'Підтвердити'}
                            </button>
                        </div>
                    </div>
                </div>,
                document.body
            )}
        </div>
    );
}