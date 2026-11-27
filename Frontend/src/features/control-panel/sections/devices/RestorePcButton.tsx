import { Button } from '@/components/ui';

import type { usePcActions } from './usePcActions';
import { RESTORE_WORD } from './words';

/**
 * «Повернути ПК» («ПГ-2», P-168 D4) — the same button on «Пристрої» and on
 * «Принтери столів». The primary act on a PC that is on and asking; beside
 * «Зареєструвати знову» on one that is silent. No confirmation: «Відкликати»
 * undoes it, and the journal names who pressed.
 */
export default function RestorePcButton({
    agentId,
    knocking,
    actions,
}: {
    agentId: number;
    knocking: boolean;
    actions: Pick<ReturnType<typeof usePcActions>, 'restore'>;
}) {
    return (
        <Button
            variant={knocking ? 'primary' : 'outline'}
            size="sm"
            isLoading={actions.restore.isPending && actions.restore.variables === agentId}
            onClick={() => actions.restore.mutate(agentId)}
        >
            {RESTORE_WORD}
        </Button>
    );
}
