import { CardBoundary } from '@/TabletApp/components/CardBoundary';
import AccessesCard from '@/features/control-panel/sections/system/AccessesCard';
import HikConnectPanel from '@/features/control-panel/sections/system/HikConnectPanel';

/**
 * «Доступи й ключі» in «Безпека» («Р-27», pass 3): the cards of «Система»
 * whose subject is access and keys, moved with their gates unchanged.
 *
 * - «Доступи та офбординг» («И-5b»): the registry of shared accesses, where
 *   each password lives in the vault («И-5») — `manage_accesses`, the director
 *   and the programmer. Below the right, one line names who keeps it instead
 *   of a card that answers 403.
 * - «Hik-Connect» («ХК-3»): the door's keys and its import — `manage_system`,
 *   the right every route behind it checks.
 *
 * The attack census («M2-29») joins here when it is built. Every card sits in
 * its own `CardBoundary`, as in «Система».
 */
interface SecurityTabProps {
    canManageAccesses: boolean;
    canManageSystem: boolean;
}

export const ACCESSES_DOOR_LINE =
    'Реєстр спільних доступів і списки офбордингу веде директор і програміст';

export default function SecurityTab({ canManageAccesses, canManageSystem }: SecurityTabProps) {
    return (
        <div className="flex flex-col gap-6">
            {canManageAccesses ? (
                <CardBoundary name="Доступи та офбординг">
                    <AccessesCard />
                </CardBoundary>
            ) : (
                <p className="rounded-lg border border-line px-4 py-3 text-sm text-ink-muted">
                    {ACCESSES_DOOR_LINE}
                </p>
            )}
            {canManageSystem && (
                <CardBoundary name="Hik-Connect">
                    <HikConnectPanel />
                </CardBoundary>
            )}
        </div>
    );
}
