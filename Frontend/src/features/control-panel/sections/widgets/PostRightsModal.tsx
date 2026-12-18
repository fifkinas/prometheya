import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { Button, Modal, Select, Switch, useConfirm, useToast } from '@/components/ui';
import {
    staffApi,
    type PostRights,
    type PostRightsUpdatePayload,
    type SystemRolesPayload,
} from '@/api/staff.api';
import { staffKeys } from '@/api/queryKeys';
import PanelSectionsField from './PanelSectionsField';
import PermissionMatrix from './PermissionMatrix';
import { bundleBlock, catalogFields } from './permissionHints';
import { SECTIONS_OPEN_FROM_RANK, sameSections } from './panelSections';
import { rankOptions } from './rankOptions';

/**
 * «Права посади» — what the post grants, edited as the post's own property.
 *
 * Since D1 every post owns its bundle: a new post starts as a clone of
 * «Працівник», and this dialog is where MANAGE_SYSTEM raises it. The name and
 * the code are not here on purpose — the bundle's name IS the post's name,
 * and renaming a post is the dictionary's business, not a rights edit.
 *
 * Narrowing the bundle logs its wearers out the moment «Зберегти» is pressed
 * (the server bumps every holder), so a removal is confirmed out loud first —
 * the same words «Системні ролі» uses, because it is the same act.
 *
 * Since «Л-2d» fix 1 the screen has a READER who is not a writer: the rights of
 * a post are read on `manage_posts` — the HR manager's right, and the right
 * «Довідник посад» itself opens on — and saved on `manage_system`. Whether this
 * viewer may save is the payload's own `editable`, and the sentence beside the
 * greyed controls is the server's `refusal`. Nothing here decides it: a copy of
 * that rule on this side is a copy that can drift.
 */

interface PostRightsModalProps {
    specId: number;
    specLabel: string;
    /**
     * The bundle list — the rank Select derives its «як «Бригадир»» names from
     * it. Absent for a reader who may not edit bundles and therefore never
     * asked for the list; the level is then a line rather than a dropdown.
     */
    payload?: SystemRolesPayload;
    onClose: () => void;
}

function PostRightsForm({
    specId,
    specLabel,
    rights,
    payload,
    onClose,
}: PostRightsModalProps & { rights: PostRights }) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    const [rank, setRank] = useState(rights.rank);
    const [isManagement, setIsManagement] = useState(rights.is_management);
    const [longSession, setLongSession] = useState(rights.long_session);
    const [granted, setGranted] = useState<string[]>(rights.permissions);
    const [sections, setSections] = useState<string[] | null>(
        rights.control_panel_sections ?? null,
    );

    const labelOf = (code: string) =>
        rights.all_permissions.find((p) => p.code === code)?.label ?? code;
    const removed = rights.permissions.filter((code) => !granted.includes(code));
    // From rank 5 up the list is not an option, so the save carries «all»
    // whatever the switch was left on; sent only when it differs from what
    // is stored — absent is «не чіпати» on the server.
    const savedSections = rank >= SECTIONS_OPEN_FROM_RANK ? null : sections;
    const sectionsChanged = !sameSections(savedSections, rights.control_panel_sections ?? null);
    const sectionsEmpty = savedSections !== null && savedSections.length === 0;
    // Rule 10 («Ж-14»): the draft read by the server's plain-post test. A post
    // the HR officer gives today that this save takes out of plain leaves
    // her list, so the save says so first. The group is not edited here.
    const plainRights = new Set(rights.plain_rights);
    const draftPlain =
        rank === 0 &&
        !isManagement &&
        !longSession &&
        (savedSections ?? []).length === 0 &&
        granted.every((code) => plainRights.has(code));
    const leavesPlain = rights.appointed_by?.plain === true && !draftPlain;

    const saveMut = useMutation({
        mutationFn: () => {
            const body: PostRightsUpdatePayload = {
                rank,
                permissions: granted,
                is_management: isManagement,
                long_session: longSession,
                ...(sectionsChanged ? { control_panel_sections: savedSections } : {}),
            };
            return staffApi.updatePostRights(specId, body);
        },
        onSuccess: (res) => {
            // The actor may wear this very bundle: the response then carried a
            // replacement cookie, and they are not among the people who have
            // to sign in again — the number must not say they are.
            const { sessions_ended, session_refreshed } = res.data;
            const others = session_refreshed ? sessions_ended - 1 : sessions_ended;
            toast.success(
                others > 0
                    ? `Права посади «${specLabel}» збережено. Активних сесій завершено: ${others}`
                    : `Права посади «${specLabel}» збережено`,
            );
            void queryClient.invalidateQueries({ queryKey: staffKeys.postRights(specId) });
            void queryClient.invalidateQueries({ queryKey: staffKeys.specializations() });
            void queryClient.invalidateQueries({ queryKey: staffKeys.systemRoles() });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
            onClose();
        },
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const submit = async () => {
        if (leavesPlain) {
            const ok = await confirm({
                title: 'Посаду призначатимуть лише керівники',
                message:
                    `Після цього посаду «${specLabel}» призначатимуть лише керівники - ` +
                    `у кадровика вона зникне зі списку. Людей на посаді: ${rights.on_post}.`,
                confirmLabel: 'Зберегти права',
            });
            if (!ok) return;
        }
        // Taking a right away logs the post's wearers out the moment the save
        // lands, and pressing «Зберегти» again does not undo it — said first.
        if (removed.length > 0 && rights.holders > 0) {
            const ok = await confirm({
                title: 'Забрати права?',
                message:
                    `Посада «${specLabel}» втрачає права: ${removed.map(labelOf).join(', ')}. ` +
                    `Осіб із цими правами: ${rights.holders} - їхні активні сесії буде завершено, ` +
                    'увійти доведеться заново.',
                confirmLabel: 'Забрати права',
                danger: true,
            });
            if (!ok) return;
        }
        saveMut.mutate();
    };

    const editable = rights.editable;

    return (
        <div className="flex flex-col gap-4">
            <p className="rounded-md bg-surface-raised px-3 py-2 text-sm text-ink-muted">
                Базові права кожного, хто обіймає цю посаду. Зміна посади в картці людини скидає її
                права саме до цього набору; особисті винятки правляться в досьє.
            </p>

            {/* Rule 10 («Ж-14»): who gives this post, in the server's words. */}
            {rights.appointed_by && (
                <p className="m-0 text-sm text-ink">
                    <span className="font-semibold">Хто призначає: </span>
                    {rights.appointed_by.text}
                </p>
            )}

            {/* The server's own sentence, at the top of what it refuses —
                before the form rather than after the save. */}
            {!editable && rights.refusal && (
                <p className="rounded-md bg-warning/10 px-3 py-2 text-sm text-ink-muted">
                    {rights.refusal}
                </p>
            )}

            {/* A dropdown only where it can be used AND named: without the
                bundle list the steps have no names, and «4» alone teaches
                nobody anything. */}
            {editable && payload ? (
                <Select
                    label="Рівень"
                    value={String(rank)}
                    options={rankOptions(payload.data, payload.viewer_rank, rank, 0)}
                    onChange={(e) => setRank(Number(e.target.value))}
                    hint="Рівень вирішує, хто кого може редагувати. Підняти посаду до свого рівня або вище не можна."
                />
            ) : (
                <p className="flex flex-wrap items-baseline gap-2 text-sm text-ink">
                    <span className="text-ink-muted">Рівень:</span>
                    <b>{rank}</b>
                    <span className="text-xs text-ink-muted">
                        Рівень вирішує, хто кого може редагувати.
                    </span>
                </p>
            )}

            <Switch
                checked={isManagement}
                disabled={!editable}
                onChange={setIsManagement}
                label="Керівна посада"
                description="Людина зникає зі списків бригадира й авто-явки: керівник не стоїть на позиції"
                className="rounded-lg border border-line px-3 py-2.5"
            />
            <Switch
                checked={longSession}
                disabled={!editable}
                onChange={setLongSession}
                label="Вхід із паролем і Telegram"
                description="Замість сканування QR-коду з екрана столу. Реєстрація на таку посаду вимагатиме телефон або пошту - інакше людина не увійде взагалі"
                className="rounded-lg border border-line px-3 py-2.5"
            />

            <div className="border-t border-line pt-4">
                <h4 className="mb-1 text-sm font-semibold text-ink">Права</h4>
                <p className="mb-3 text-xs text-ink-muted">
                    {editable
                        ? 'Видати право, якого немає у вас, не можна - такі рядки неактивні.'
                        : 'Усе, що може кожен, хто обіймає цю посаду.'}
                </p>
                <PermissionMatrix
                    groups={rights.permission_groups}
                    headingLevel={5}
                    rows={rights.all_permissions.map((permission) => {
                        const held = rights.viewer_permissions.includes(permission.code);
                        const checked = granted.includes(permission.code);
                        // «Ч-2»: a post's bundle is never «Програміст», and the
                        // rank-5 keys need the post's bundle at rank 5.
                        const blocked = bundleBlock(permission, {
                            rank,
                            checked,
                            isProgrammer: false,
                            isExternal: rights.is_external ?? false,
                        });
                        return {
                            code: permission.code,
                            label: permission.label,
                            checked,
                            ...catalogFields(permission),
                            disabled: !editable || !held || blocked !== undefined,
                            ...(editable && !held
                                ? { description: 'Цього права немає у вас' }
                                : editable && blocked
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

            <PanelSectionsField
                value={sections}
                onChange={setSections}
                granted={granted}
                rank={rank}
                disabled={!editable}
                labelOf={labelOf}
            />

            <div className="flex justify-end gap-2 border-t border-line pt-4">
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
                        Зберегти
                    </Button>
                )}
            </div>
        </div>
    );
}

export default function PostRightsModal(props: PostRightsModalProps) {
    const { specId, specLabel, onClose } = props;
    // Fresh from the tables, not the registry cache: this is the screen
    // somebody just saved on, and it must show what was saved.
    const { data: rights, error } = useQuery({
        queryKey: staffKeys.postRights(specId),
        queryFn: () => staffApi.getPostRights(specId),
        staleTime: 0,
    });

    return (
        <Modal isOpen onClose={onClose} size="md" title={`Права посади: ${specLabel}`}>
            {error ? (
                <p role="alert" className="py-4 text-center text-sm font-semibold text-danger">
                    {error.message}
                </p>
            ) : rights ? (
                // The form seeds its state from the answer, so it must not
                // mount before the answer exists — hence the split component.
                <PostRightsForm {...props} rights={rights} />
            ) : (
                <p className="py-4 text-center text-sm font-semibold text-ink-subtle">
                    Завантаження…
                </p>
            )}
        </Modal>
    );
}
