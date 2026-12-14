import type { BatteryInsight } from '@/api/orderInsight.api';

/** The page of one battery as `services/order_insight.py` answers it («ЗВ-14»). */
export function batteryInsight(over: Partial<BatteryInsight> = {}): BatteryInsight {
    const silent = {
        scans: 0,
        per_hour: null,
        seconds: null,
        why: 'no_scans' as const,
        norm: null,
        norm_why: 'no_norm' as const,
    };
    const counts = [380, 420, 390, 310, 160, 0, 45];
    return {
        at: '2026-12-14T14:05:00+02:00',
        card: {
            id: 7,
            article: 'PRO-3S4P-21700-EVE50PL-01',
            display_name: '3S4P EVE 50PL',
            color: null,
            cell_code: 'EVE50PL',
            is_active: true,
            media: { photo: null, model3d: null, model3d_thumb: null },
        },
        orders: {
            why: null,
            data: {
                orders: [
                    {
                        order_id: 4,
                        order_number: 'ORD-00004',
                        customer: 'ВІМСАП',
                        external_number: null,
                        due_date: '2026-12-31',
                        item_id: 40,
                        stages: [{ stage: 'assembled', word: 'Збірка', count: 1920 }],
                        ordered: 2010,
                        ready: 1920,
                        sent: 1920,
                        on_shelf: 0,
                        left: 90,
                    },
                ],
                totals: { ordered: 2010, ready: 1920, sent: 1920, on_shelf: 0, left: 90 },
            },
        },
        tempo: {
            why: null,
            data: {
                days: 5,
                stages: [
                    {
                        stage: 'assembled',
                        scans: 45,
                        per_hour: 200,
                        seconds: 18,
                        why: null,
                        norm: 180,
                        norm_why: null,
                    },
                    { stage: 'welded', ...silent },
                    { stage: 'soldered', ...silent },
                    { stage: 'testing', ...silent },
                ],
            },
        },
        made: {
            why: null,
            data: {
                today: 45,
                yesterday_same_time: 0,
                days: counts.map((count, i) => ({
                    date: `2026-12-${String(8 + i).padStart(2, '0')}`,
                    count,
                })),
            },
        },
        scrap: { data: null, why: 'no_scrap' },
        stock: { data: null, why: 'no_bom' },
        people: {
            why: null,
            data: [
                {
                    worker_id: 1,
                    full_name: 'Працівник 1',
                    post_label: 'Складання',
                    stages: [{ stage: 'assembled', packs: 28 }],
                },
                {
                    worker_id: null,
                    full_name: null,
                    post_label: null,
                    stages: [{ stage: 'assembled', packs: 17 }],
                },
            ],
        },
        ...over,
    };
}
