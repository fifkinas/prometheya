import { Switch } from '@/components/ui';
import { NAV } from '@/features/control-panel/nav';
import PermissionMatrix from './PermissionMatrix';
import { SECTIONS_OPEN_FROM_RANK } from './panelSections';

/**
 * The sections a list can name: the ones behind a right. A section behind a
 * rank («Розподіл», «И-6e») opens from rank 5, and a list exists only below
 * it — a tick for it would be a switch on a door that stays shut.
 */
const LISTABLE = NAV.filter(
    (item): item is Extract<(typeof NAV)[number], { permission: string }> => 'permission' in item,
);

interface PanelSectionsFieldProps {
    /** null — every section the rights open; a list — those and no others. */
    value: string[] | null;
    onChange: (next: string[] | null) => void;
    /** The rights the form is about to save: the floor under every section. */
    granted: readonly string[];
    /** The step the form is about to save. */
    rank: number;
    disabled: boolean;
    /** Names a right, for the line under a section the rights do not open. */
    labelOf: (code: string) => string;
}

/**
 * «Розділи панелі керування» — which sections a bundle's panel draws («Р-16»).
 *
 * Shared by «Системні ролі» and «Права посади», because it is one column on one
 * row whichever screen edits it. The list narrows and never widens: a section
 * still needs its own right, so a section the ticks above do not open is drawn
 * greyed with the right it is waiting for, not offered as if a tick here could
 * open it. Nothing is drawn for a bundle without the panel right — the list
 * would be a setting for a door that stays shut.
 */
export default function PanelSectionsField({
    value,
    onChange,
    granted,
    rank,
    disabled,
    labelOf,
}: PanelSectionsFieldProps) {
    if (!granted.includes('access_control_panel')) return null;

    const heading = (
        <h4 className="mb-1 text-sm font-semibold text-ink">Розділи панелі керування</h4>
    );

    if (rank >= SECTIONS_OPEN_FROM_RANK) {
        return (
            <div className="border-t border-line pt-4">
                {heading}
                <p className="text-xs text-ink-muted">
                    Набір рівня {SECTIONS_OPEN_FROM_RANK} і вище бачить усі розділи, які відкривають
                    його права.
                </p>
            </div>
        );
    }

    const opens = (permission: string) => granted.includes(permission);
    const openedNow = LISTABLE.filter((item) => opens(item.permission));

    return (
        <div className="border-t border-line pt-4">
            {heading}
            <p className="mb-3 text-xs text-ink-muted">
                Список лише звужує панель: розділ видно, коли в набору є і галочка тут, і право
                цього розділу.
            </p>
            <Switch
                checked={value === null}
                disabled={disabled}
                onChange={(all) => onChange(all ? null : openedNow.map((item) => item.id))}
                label="Усі, які відкривають права"
                description={
                    openedNow.length > 0
                        ? `Зараз це: ${openedNow.map((item) => item.label).join(', ')}`
                        : 'Права цього набору не відкривають жодного розділу'
                }
                className="rounded-lg border border-line px-3 py-2.5"
            />
            {value !== null && (
                <div className="mt-3">
                    <PermissionMatrix
                        rows={LISTABLE.map((item) => ({
                            code: item.id,
                            label: item.label,
                            checked: value.includes(item.id),
                            disabled: disabled || !opens(item.permission),
                            ...(opens(item.permission)
                                ? {}
                                : { description: `Потрібне право «${labelOf(item.permission)}»` }),
                        }))}
                        onToggle={(id, next) =>
                            onChange(
                                next
                                    ? LISTABLE.map((item) => item.id as string).filter(
                                          (existing) => existing === id || value.includes(existing),
                                      )
                                    : value.filter((existing) => existing !== id),
                            )
                        }
                    />
                    {value.length === 0 && (
                        <p role="alert" className="mt-2 text-sm text-warning">
                            {'Позначте хоча б один розділ - або увімкніть «Усі, які відкривають ' +
                                'права». Якщо панель цьому набору не потрібна, зніміть право ' +
                                `«${labelOf('access_control_panel')}».`}
                        </p>
                    )}
                </div>
            )}
        </div>
    );
}
