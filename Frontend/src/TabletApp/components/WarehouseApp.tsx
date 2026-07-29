import { useState } from 'react';
import { useNavigate } from 'react-router-dom';

export default function WarehouseApp() {
    const navigate = useNavigate();
    const [inventory] = useState([
        { id: 1, name: 'Нікелева стрічка', stock: 150, unit: 'м' },
        { id: 2, name: 'Елементи 21700 EVE', stock: 3200, unit: 'шт' }
    ]);

    return (
        <div style={{ minHeight: '100vh', backgroundColor: '#09090b', color: '#fff', padding: '30px' }}>
            <div style={{ maxWidth: '800px', margin: '0 auto' }}>

                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '40px' }}>
                    <h1 style={{ fontSize: '2.5rem', fontWeight: 900, color: '#eab308', margin: 0, textTransform: 'uppercase' }}>
                        📦 Склад 2.0
                    </h1>
                    <button onClick={() => navigate('/')} style={{ background: '#27272a', color: '#fff', border: 'none', padding: '12px 20px', borderRadius: '12px', fontWeight: 'bold', cursor: 'pointer' }}>
                        🚪 Вийти
                    </button>
                </div>

                <div style={{ display: 'grid', gap: '20px' }}>
                    {inventory.map(item => (
                        <div key={item.id} style={{ background: '#18181b', border: '1px solid #3f3f46', borderRadius: '20px', padding: '25px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                            <div>
                                <h2 style={{ margin: '0 0 10px 0', fontSize: '1.5rem' }}>{item.name}</h2>
                                <span style={{ fontSize: '2rem', fontWeight: 900, color: '#10b981' }}>{item.stock}</span>
                                <span style={{ color: '#a1a1aa', marginLeft: '10px', fontSize: '1.2rem' }}>{item.unit}</span>
                            </div>
                            <div style={{ display: 'flex', gap: '10px' }}>
                                <button style={{ background: '#3b82f6', color: '#fff', border: 'none', padding: '15px 25px', borderRadius: '12px', fontSize: '1.1rem', fontWeight: 'bold', cursor: 'pointer' }}>
                                    📥 ПРИЙОМ
                                </button>
                                <button style={{ background: '#ef4444', color: '#fff', border: 'none', padding: '15px 25px', borderRadius: '12px', fontSize: '1.1rem', fontWeight: 'bold', cursor: 'pointer' }}>
                                    📤 ВИДАЧА
                                </button>
                            </div>
                        </div>
                    ))}
                </div>

            </div>
        </div>
    );
}