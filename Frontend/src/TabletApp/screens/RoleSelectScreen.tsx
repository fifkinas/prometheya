import type { Role } from '@/types';
import { ROLE_TRANSLATIONS } from '@/lib/roles';
import type { useTabletCore } from '@/TabletApp/useTabletCore';
import { SECONDARY, SQUARE_BASE } from './kioskStyles';

type TabletCore = ReturnType<typeof useTabletCore>;

interface RoleSelectScreenProps {
    workerFullName: string;
    /** What the post answered at the unlock, not the role in hand. */
    suggestedRole: Role;
    actions: TabletCore['actions'];
}

/**
 * Pick today's label series — the fallback since «Р-13», not the first screen.
 *
 * A badge scan now opens straight on the run length when the person's post
 * says which series to print. This is what a post that says nothing lands on —
 * a packer, a trainee the dictionary cannot place — and what «Змінити роль»
 * goes back to, because a person's task differs from their post often enough
 * and the tablet is not the place to argue about it.
 */
export default function RoleSelectScreen({
    workerFullName,
    suggestedRole,
    actions,
}: RoleSelectScreenProps) {
    // Two ways here, two different sentences. A post that answered nothing
    // leaves the person the only one who can say; a person who came back from
    // the print screen has already been told what his post says and is
    // changing it on purpose.
    const subline = suggestedRole
        ? `Посада каже «${ROLE_TRANSLATIONS[suggestedRole]}». Оберіть іншу, якщо сьогодні інша робота.`
        : 'Посада не каже, яка це етикетка. Оберіть роль.';

    return (
        <div className="flex w-full max-w-[1200px] animate-rise flex-col items-center gap-[4vmin]">
            <div className="flex flex-col items-center gap-[1.5vmin]">
                <h1 className="text-center text-st-title font-semibold text-ink">
                    {workerFullName ? `Хто ви сьогодні, ${workerFullName}?` : 'Хто ви сьогодні?'}
                </h1>

                <p className="m-0 text-center text-st-header text-ink-muted">{subline}</p>
            </div>

            <div className="flex w-full justify-center gap-[4vmin]">
                <button
                    className={`${SQUARE_BASE} border-accent bg-accent text-on-accent`}
                    onClick={() => {
                        actions.setRole('solderer');
                        actions.setCurrentStep('AMOUNT_INPUT');
                    }}
                >
                    Паяльник
                </button>
                <button
                    className={`${SQUARE_BASE} border-accent bg-surface text-accent-text`}
                    onClick={() => {
                        actions.setRole('welder');
                        actions.setCurrentStep('AMOUNT_INPUT');
                    }}
                >
                    Зварник
                </button>
            </div>

            <button className={SECONDARY} onClick={actions.resetToStart}>
                Назад до QR
            </button>
        </div>
    );
}
