import { ShieldCheck } from 'lucide-react';

import { Switch } from '@/components/ui';

interface DossierPanelAccessProps {
    /** The bundle the person holds — it decides whether this block exists. */
    roleCode: string;
    roleLabel: string;
    isElite: boolean;
    /**
     * Whether the person's BUNDLE already opens the panel, read from its
     * permissions. `undefined` while the bundle list is still loading, which
     * reads the same as "no" here: the switch is the safe thing to draw.
     */
    panelAccessFromRole: boolean | undefined;
    onChange: (next: boolean) => void;
    isPending: boolean;
}

/**
 * The panel-access override, and only ever that.
 *
 * core/security.py adds ACCESS_CONTROL_PANEL from `is_elite` only when the
 * person's role has not already granted it. So on a top-tier bundle the switch
 * showed «вимкнено» while its owner was standing inside the panel, and flipping
 * it changed nothing at all: «что это за магия такая… кнопка просто не рабочая»
 * (owner, 19.08.2026). Whether the role grants it is data the dossier already
 * has — `permissions` on each bundle from «Системні ролі» — so it is read, not
 * guessed from a role list.
 */
export default function DossierPanelAccess({
    roleCode,
    roleLabel,
    isElite,
    panelAccessFromRole,
    onChange,
    isPending,
}: DossierPanelAccessProps) {
    // Read the rights before the role name. The list below is a fallback for
    // the bundles that ship, and it went stale the moment «Програміст» was
    // added: the code was not on it, so the one bundle that most obviously
    // opens the panel had nothing to say about the panel at all. Anything
    // holding the right — a bundle the owner invented this morning included —
    // gets the sentence explaining where the access comes from.
    if (panelAccessFromRole) {
        return (
            <div className="rounded-lg border border-line-strong bg-surface-raised/40 p-4">
                <span className="inline-flex items-center gap-2 text-sm font-semibold text-ink">
                    <ShieldCheck size={16} aria-hidden="true" />
                    Доступ до Панелі керування — за роллю «{roleLabel}»
                </span>
                <p className="mt-1 text-xs text-ink-muted">
                    Окремий дозвіл не потрібен. Щоб забрати доступ, змініть роль вище або приберіть
                    право «Доступ до панелі» з цього набору у «Системних ролях».
                </p>
            </div>
        );
    }

    // Only bundles that could hold the panel at all: on a rank-and-file worker
    // the switch would be a promise nothing behind it keeps.
    if (!['sub_admin', 'hr', 'super_admin', 'programmer'].includes(roleCode)) {
        return null;
    }

    return (
        <Switch
            checked={isElite}
            // In flight the switch cannot be trusted to show the truth yet,
            // and a second tap would race the first.
            disabled={isPending}
            onChange={onChange}
            label="Доступ до Панелі керування"
            description="Елітний бригадир бачить панель, але не журнал дій і не системні налаштування"
            className="rounded-lg border border-line-strong bg-surface-raised/40 p-4 transition-colors hover:border-accent/50"
        />
    );
}
