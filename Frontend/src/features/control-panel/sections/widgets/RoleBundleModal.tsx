import { useMemo, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { Badge, Button, Input, Modal, Select, Switch, useConfirm, useToast } from '@/components/ui';
import { staffApi, type SystemRole, type SystemRolesPayload } from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import PanelSectionsField from './PanelSectionsField';
import PermissionMatrix from './PermissionMatrix';
import { bundleBlock, catalogFields } from './permissionHints';
import { SECTIONS_OPEN_FROM_RANK, sameSections } from './panelSections';
import { rankOptions } from './rankOptions';
import { BUNDLE_KIND_LABEL, canManageRank, roleCodeFromLabel } from '@/lib/roles';

/**
 * Creating and editing one «набір прав» (batch 10).
 *
 * The rights are data now, so this dialog is the one place they can be switched
 * off — including the click that would lock the plant out of its own system.
 * Every guard the server enforces is mirrored here, not to protect the server
 * (it refuses regardless) but so the director sees WHY a row is grey instead of
 * meeting a 403 after filling the form in:
 *
 * - The break-glass bundle — `super_admin`, labelled «Директор» since «Ж-1b» —
 *   cannot be deleted, and the two rights it repairs the system with cannot be
 *   unticked. Everything else on it is an ordinary checkbox.
 *   The owner, 21.08.2026: «я не могу поставить галочки».
 *   It used to be read-only in full, and so did the retired «Директор» bundle,
 *   which stood on the same step as the director reading it. The warning on
 *   screen prints `bundle.label` rather than a literal for the same reason the
 *   rename was possible at all: the label is the one thing on this row a
 *   director may change, and a hardcoded word would go stale the day they do.
 * - A bundle above your own level is read-only; one on your own level is
 *   editable only with full authority — the ladder `canManageRank` applies to
 *   people, applied here to their bundles.
 * - A right you do not hold yourself cannot be handed to anyone.
 * - A bundle somebody wears, or a post hands out, cannot be deleted.
 */

interface RoleBundleModalProps {
    /** The bundle being edited; `null` opens the dialog in create mode. */
    bundle: SystemRole | null;
    /** Everything GET /admin/roles said — the columns, the ladder, the limits. */
    payload: SystemRolesPayload;
    onClose: () => void;
}

export default function RoleBundleModal({ bundle, payload, onClose }: RoleBundleModalProps) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [label, setLabel] = useState(bundle?.label ?? '');
    // Touched once by hand, the code stops following the name: renaming a
    // bundle must never silently propose a different code.
    const [code, setCode] = useState(bundle?.role ?? '');
    const [codeTouched, setCodeTouched] = useState(Boolean(bundle));
    const [rank, setRank] = useState(bundle?.rank ?? 0);
    const [isManagement, setIsManagement] = useState(bundle?.is_management ?? false);
    const [longSession, setLongSession] = useState(bundle?.long_session ?? false);
    const [granted, setGranted] = useState<string[]>(
        () => bundle?.permissions.map((p) => p.code) ?? [],
    );
    const [sections, setSections] = useState<string[] | null>(
        bundle?.control_panel_sections ?? null,
    );

    const isNew = bundle === null;
    // A post's own bundle is read-only here whatever the reader's rank
    // («Л-2d», fix 2): the server refuses this route for it outright
    // («Це базові права посади — їх редагують у «Довіднику посад»»), so an
    // editable form would be a filled form answered with a 403.
    const isPostBase = bundle?.is_post_base === true;
    const editable = isNew || (!isPostBase && canManageRank(payload.viewer_rank, bundle.rank));
    const usage = bundle ? bundle.holders + bundle.posts : 0;
    const locked = useMemo(() => bundle?.locked_permissions ?? [], [bundle]);
    // A protected bundle keeps its step: dropping «Директор» to rank 0 would
    // strand the recovery account below the people it exists to outrank.
    const rankFloor = locked.length > 0 ? (bundle?.rank ?? 0) : 0;
    // The floor is added back on the way out, not merely drawn as ticked: a
    // bundle that somehow arrived without one of these must not be saved
    // without it either.
    const toSave = useMemo(() => Array.from(new Set([...granted, ...locked])), [granted, locked]);
    const removed = useMemo(
        () => (bundle?.permissions ?? []).filter((p) => !toSave.includes(p.code)),
        [bundle, toSave],
    );
    // The same three facts «Права посади» works out (see PanelSectionsField):
    // rank 5 and up saves «all», the list is sent only when it changed, and an
    // empty list holds the save.
    const savedSections = rank >= SECTIONS_OPEN_FROM_RANK ? null : sections;
    const sectionsChanged = !sameSections(savedSections, bundle?.control_panel_sections ?? null);
    const sectionsEmpty = savedSections !== null && savedSections.length === 0;
    const labelOf = (permission: string) =>
        payload.all_permissions.find((p) => p.code === permission)?.label ?? permission;

    const refresh = () => {
        void queryClient.invalidateQueries({ queryKey: staffKeys.systemRoles() });
        // Posts carry a bundle each, and the roster shows the role people wear.
        void queryClient.invalidateQueries({ queryKey: staffKeys.specializations() });
        void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
    };

    // The two calls answer differently — a creation has no sessions to end —
    // so the mutation normalises them into the one shape onSuccess reads.
    const saveMut = useMutation({
        mutationFn: async (): Promise<{
            code: string;
            sessionsEnded: number;
            sessionRefreshed: boolean;
        }> => {
            if (isNew) {
                const res = await staffApi.createSystemRole({
                    code: code.trim(),
                    label: label.trim(),
                    rank,
                    permissions: toSave,
                    is_management: isManagement,
                    long_session: longSession,
                });
                return { code: res.data.code, sessionsEnded: 0, sessionRefreshed: false };
            }
            const res = await staffApi.updateSystemRole(bundle.role, {
                label: label.trim(),
                rank,
                permissions: toSave,
                is_management: isManagement,
                long_session: longSession,
                ...(sectionsChanged ? { control_panel_sections: savedSections } : {}),
            });
            return {
                code: bundle.role,
                sessionsEnded: res.data.sessions_ended,
                sessionRefreshed: res.data.session_refreshed,
            };
        },
        onSuccess: ({ sessionsEnded, sessionRefreshed }) => {
            // A director editing the bundle on their own back is counted among
            // the holders the server logged out, but the same response handed
            // them a replacement cookie -- so they are not one of the people
            // who have to sign in again, and the number must not say they are.
            const others = sessionRefreshed ? sessionsEnded - 1 : sessionsEnded;
            toast.success(
                isNew
                    ? `Набір прав «${label.trim()}» створено`
                    : others > 0
                      ? `Набір прав збережено. Активних сесій завершено: ${others}`
                      : 'Набір прав збережено',
            );
            refresh();
            onClose();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const deleteMut = useMutation({
        mutationFn: () => staffApi.deleteSystemRole(bundle?.role ?? ''),
        onSuccess: () => {
            toast.success('Набір прав видалено');
            refresh();
            onClose();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const submit = async () => {
        if (label.trim().length < 2) {
            toast.error('Вкажіть назву набору прав');
            return;
        }
        if (isNew && code.trim().length < 2) {
            toast.error('Вкажіть код набору - малі латинські літери, цифри та підкреслення');
            return;
        }
        // Taking a right away logs its holders out. That is the point, but it
        // happens the moment «Зберегти» is pressed and it is not undoable by
        // pressing it again — so it is said out loud first.
        if (removed.length > 0 && (bundle?.holders ?? 0) > 0) {
            const ok = await confirm({
                title: 'Забрати права?',
                message:
                    `Набір «${label.trim()}» втрачає права: ${removed.map((p) => p.label).join(', ')}. ` +
                    `Осіб із цим набором: ${bundle?.holders ?? 0} - їхні активні сесії буде завершено, ` +
                    'увійти доведеться заново.',
                confirmLabel: 'Забрати права',
                danger: true,
            });
            if (!ok) return;
        }
        saveMut.mutate();
    };

    const handleDelete = async () => {
        const ok = await confirm({
            title: 'Видалити набір прав?',
            message: `«${bundle?.label}» зникне зі списку. Люди й посади на ньому цього не переживуть, тому набір видаляється лише коли його ніхто не носить.`,
            confirmLabel: 'Видалити',
            danger: true,
        });
        if (!ok) return;
        deleteMut.mutate();
    };

    return (
        <Modal
            isOpen
            onClose={onClose}
            size="md"
            title={
                isNew
                    ? 'Новий набір прав'
                    : isPostBase
                      ? `Набір посади: ${bundle.label}`
                      : `Набір прав: ${bundle.label}`
            }
        >
            <div className="flex flex-col gap-4">
                {isPostBase ? (
                    <p className="rounded-md bg-surface-raised px-3 py-2 text-sm text-ink-muted">
                        Це базові права посади «{bundle.label}» - усе, що може кожен, хто її
                        обіймає. Змінюють їх у рядку посади, кнопкою «Права посади».
                    </p>
                ) : (
                    !editable && (
                        <p className="rounded-md bg-surface-raised px-3 py-2 text-sm text-ink-muted">
                            Цей набір прав вище за ваш рівень - змінити його може лише вищий
                            керівник.
                        </p>
                    )
                )}

                {editable && bundle && locked.length > 0 && (
                    <p className="rounded-md bg-warning/10 px-3 py-2 text-sm text-ink-muted">
                        «{bundle.label}» - аварійний доступ до системи. Набір змінюється як
                        будь-який інший, але два права нижче з нього не знімаються і рівень не
                        знижується: саме ними систему відновлюють, якщо решту вимкнено помилково.
                    </p>
                )}

                <Input
                    label="Назва"
                    placeholder="напр. «Контролер якості»"
                    value={label}
                    maxLength={60}
                    disabled={!editable}
                    onChange={(e) => {
                        setLabel(e.target.value);
                        if (!codeTouched) setCode(roleCodeFromLabel(e.target.value));
                    }}
                />

                {isNew ? (
                    <Input
                        label="Код (латиницею)"
                        placeholder="quality_control"
                        value={code}
                        maxLength={40}
                        onChange={(e) => {
                            setCodeTouched(true);
                            setCode(e.target.value.toLowerCase());
                        }}
                        hint="Технічна назва, яку бачить лише система. Заповнюється сама з назви; змінити її після створення не можна."
                    />
                ) : (
                    <div className="flex flex-wrap items-center gap-2 text-xs text-ink-muted">
                        <span>Код: </span>
                        <code className="rounded bg-surface-raised px-1.5 py-0.5">
                            {bundle.role}
                        </code>
                        {/* «Створений вручну» would be true of a post's bundle
                            and would still say the wrong thing: nobody typed
                            it, the post did — so it says which kind it is
                            instead («Л-2d», fix 3). */}
                        {isPostBase ? (
                            <Badge tone="neutral" size="sm">
                                {BUNDLE_KIND_LABEL.post}
                            </Badge>
                        ) : (
                            <Badge tone={bundle.is_builtin ? 'info' : 'neutral'} size="sm">
                                {bundle.is_builtin ? 'Вбудований' : 'Створений вручну'}
                            </Badge>
                        )}
                        <span>
                            Носять: {bundle.holders} · Посад за замовчуванням: {bundle.posts}
                        </span>
                    </div>
                )}

                <Select
                    label="Рівень"
                    value={String(rank)}
                    disabled={!editable}
                    options={rankOptions(payload.data, payload.viewer_rank, rank, rankFloor)}
                    onChange={(e) => setRank(Number(e.target.value))}
                    hint="Рівень вирішує, хто кого може редагувати. Створити набір на своєму рівні або вище не можна - саме це й не дає обійти керівника."
                />

                <Switch
                    checked={isManagement}
                    disabled={!editable}
                    onChange={setIsManagement}
                    label="Керівний набір"
                    description="Людина зникає зі списків бригадира й авто-явки: керівник не стоїть на позиції"
                    className="rounded-lg border border-line px-3 py-2.5"
                />
                <Switch
                    checked={longSession}
                    disabled={!editable}
                    onChange={setLongSession}
                    label="Вхід із паролем і Telegram"
                    description="Замість сканування QR-коду з екрана столу. Такому набору потрібен прив'язаний Telegram, інакше людина не увійде взагалі"
                    className="rounded-lg border border-line px-3 py-2.5"
                />

                <div className="border-t border-line pt-4">
                    <h4 className="mb-1 text-sm font-semibold text-ink">Права</h4>
                    <p className="mb-3 text-xs text-ink-muted">
                        Видати право, якого немає у вас, не можна - такі рядки неактивні.
                    </p>
                    <PermissionMatrix
                        groups={payload.permission_groups}
                        headingLevel={5}
                        rows={payload.all_permissions.map((permission) => {
                            const held = payload.viewer_permissions.includes(permission.code);
                            const isLocked = locked.includes(permission.code);
                            const checked = toSave.includes(permission.code);
                            // «Ч-2»: the rank-5 keys and the programmer's pair,
                            // greyed with the reason `role_service` would give.
                            const blocked = bundleBlock(permission, {
                                rank,
                                checked,
                                isProgrammer: bundle?.role === 'programmer',
                                isExternal: bundle?.is_external ?? false,
                            });
                            return {
                                code: permission.code,
                                label: permission.label,
                                checked,
                                ...catalogFields(permission),
                                disabled: !editable || !held || isLocked || blocked !== undefined,
                                ...(isLocked
                                    ? { description: 'Незнімне: цим правом систему відновлюють' }
                                    : !held
                                      ? { description: 'Цього права немає у вас' }
                                      : blocked
                                        ? { description: blocked }
                                        : {}),
                            };
                        })}
                        onToggle={(code, next) =>
                            setGranted((current) =>
                                next
                                    ? [...current, code]
                                    : current.filter((existing) => existing !== code),
                            )
                        }
                    />
                </div>

                {/* Edited on a bundle that exists: a new one opens every
                    section its rights allow until somebody narrows it. */}
                {!isNew && (
                    <PanelSectionsField
                        value={sections}
                        onChange={setSections}
                        granted={toSave}
                        rank={rank}
                        disabled={!editable}
                        labelOf={labelOf}
                    />
                )}

                <div className="flex flex-wrap justify-between gap-2 border-t border-line pt-4">
                    {bundle && !bundle.is_builtin && editable ? (
                        <Button
                            type="button"
                            variant="danger"
                            // The server refuses either way (FK RESTRICT); saying
                            // it here names the obstacle instead of a 409.
                            disabled={usage > 0 || deleteMut.isPending}
                            isLoading={deleteMut.isPending}
                            onClick={() => void handleDelete()}
                        >
                            {usage > 0 ? 'Видалити (спочатку звільніть)' : 'Видалити'}
                        </Button>
                    ) : (
                        <span />
                    )}
                    <div className="flex gap-2">
                        <Button type="button" variant="ghost" onClick={onClose}>
                            Закрити
                        </Button>
                        {editable && (
                            <Button
                                type="button"
                                disabled={sectionsEmpty}
                                isLoading={saveMut.isPending}
                                onClick={() => void submit()}
                            >
                                {isNew ? 'Створити' : 'Зберегти'}
                            </Button>
                        )}
                    </div>
                </div>
            </div>
        </Modal>
    );
}
