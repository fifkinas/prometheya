import { TASK_TYPES } from '@/types';
import type { WorkerInfo, OrderInfo, TaskType } from '@/types';

export default function WorkLogsTab({ state, actions }: any) {
    const safeTaskTypes = Array.isArray(TASK_TYPES) ? TASK_TYPES : ['Пайка', 'Сварка', 'Збірка'];

    return (
        <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '20px' }}>
            <div style={{ background: '#18181b', padding: '25px', borderRadius: '20px', border: '1px solid #27272a' }}>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '20px', marginBottom: '20px' }}>
                    <div>
                        <label className="box-label" style={{ display: 'block', textAlign: 'left' }}>Працівник:</label>
                        <select className="kiosk-input" style={{ width: '100%', maxWidth: '100%', fontSize: '1.5rem', padding: '15px', textAlign: 'left' }} value={state.selectedWorker} onChange={e => actions.setSelectedWorker(e.target.value)}>
                            {state.safeWorkers.map((w: WorkerInfo) => <option key={w.id} value={w.id}>{w.full_name}</option>)}
                        </select>
                    </div>
                    <div>
                        <label className="box-label" style={{ display: 'block', textAlign: 'left' }}>Замовлення:</label>
                        <select className="kiosk-input" style={{ width: '100%', maxWidth: '100%', fontSize: '1.5rem', padding: '15px', textAlign: 'left' }} value={state.selectedOrder} onChange={e => actions.setSelectedOrder(e.target.value)}>
                            {state.safeOrders.map((o: OrderInfo) => <option key={o.id} value={o.id}>{o.order_number}</option>)}
                        </select>
                    </div>
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr auto', gap: '20px', alignItems: 'end' }}>
                    <div>
                        <label className="box-label" style={{ display: 'block', textAlign: 'left' }}>Тип роботи:</label>
                        <select className="kiosk-input" style={{ width: '100%', maxWidth: '100%', fontSize: '1.5rem', padding: '15px', textAlign: 'left' }} value={state.taskType} onChange={e => actions.setTaskType(e.target.value as TaskType)}>
                            {safeTaskTypes.map(type => <option key={type} value={type}>{type}</option>)}
                        </select>
                    </div>
                    <div>
                        <label className="box-label" style={{ display: 'block', textAlign: 'left' }}>Кількість:</label>
                        {/* 🔥 ЗМІНЕНО: type="text" замість "number" з inputMode="numeric" */}
                        <input className="kiosk-input" type="text" inputMode="numeric" pattern="[0-9]*" style={{ width: '100%', maxWidth: '100%', fontSize: '1.5rem', padding: '15px' }} value={state.taskAmount} onChange={e => { const val = e.target.value; if (val === '' || val === '0') actions.setTaskAmount(''); else actions.setTaskAmount(val.replace(/\D/g, '')); }} onBlur={() => { if (!state.taskAmount || parseInt(state.taskAmount) < 1) actions.setTaskAmount('1'); }} />
                    </div>
                    <button className="btn-primary" style={{ margin: 0, padding: '15px 30px', height: '62px', maxWidth: '100%' }} onClick={actions.addWorkLog}>+ ДОДАТИ</button>
                </div>
            </div>

            <div style={{ maxHeight: '30vh', overflowY: 'auto', paddingRight: '10px' }}>
                {state.workLogs.map((log: any, idx: number) => {
                    const workerName = state.safeWorkers.find((w: WorkerInfo) => w.id === log.worker_id)?.full_name || 'Невідомо';
                    const orderNum = state.safeOrders.find((o: OrderInfo) => o.id === log.order_id)?.order_number || 'Невідомо';
                    return (
                        <div key={idx} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '15px 20px', background: '#09090b', borderRadius: '15px', border: '1px dashed #f97316', marginBottom: '10px' }}>
                            <div>
                                <div style={{ fontSize: '1.4rem', fontWeight: 'bold', color: '#fff' }}>{workerName} <span style={{ color: '#eab308' }}>— {log.amount} шт. ({log.task_type})</span></div>
                                <div style={{ fontSize: '1.1rem', color: '#a1a1aa', marginTop: '5px' }}>Замовлення: {orderNum}</div>
                            </div>
                            <button onClick={() => actions.removeWorkLog(log.id, idx)} style={{ background: 'transparent', border: 'none', color: '#ef4444', fontSize: '2.5rem', cursor: 'pointer', padding: '0 10px' }}>×</button>
                        </div>
                    );
                })}
            </div>
        </div>
    );
}