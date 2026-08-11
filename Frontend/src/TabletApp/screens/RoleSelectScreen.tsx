import type { useTabletCore } from '@/TabletApp/useTabletCore';
import { SECONDARY, SQUARE_BASE } from './kioskStyles';

type TabletCore = ReturnType<typeof useTabletCore>;

interface RoleSelectScreenProps {
    workerFullName: string;
    actions: TabletCore['actions'];
}

/** After a successful QR scan: pick today's role before printing labels. */
export default function RoleSelectScreen({ workerFullName, actions }: RoleSelectScreenProps) {
    return (
        <div className="flex w-full max-w-[800px] animate-rise flex-col items-center px-5 py-10">
            <h1 className="mb-14 text-center text-5xl font-black uppercase tracking-wider text-ink">
                {workerFullName ? `Хто ви сьогодні, ${workerFullName}?` : 'Хто ви сьогодні?'}
            </h1>

            <div className="mb-14 flex w-full justify-center gap-8">
                <button
                    className={`${SQUARE_BASE} aspect-square max-w-[300px] border-accent bg-accent text-on-accent`}
                    onClick={() => {
                        actions.setRole('solderer');
                        actions.setCurrentStep('AMOUNT_INPUT');
                    }}
                >
                    Пайщик
                </button>
                <button
                    className={`${SQUARE_BASE} aspect-square max-w-[300px] border-accent bg-surface text-accent-text`}
                    onClick={() => {
                        actions.setRole('welder');
                        actions.setCurrentStep('AMOUNT_INPUT');
                    }}
                >
                    Зварщик
                </button>
            </div>

            <button className={SECONDARY} onClick={actions.resetToStart}>
                Назад до QR
            </button>
        </div>
    );
}
