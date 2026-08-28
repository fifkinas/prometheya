import { KeyRound, ShieldAlert, UserCog } from 'lucide-react';

import { Button, Select, type SelectOption } from '@/components/ui';
import { getRoleLabel } from '@/lib/roles';

interface DossierRightsProps {
    /** The saved bundle this person holds — not the one the form is editing. */
    roleCode: string;
    /** The post currently chosen in the form, which may not be the saved one. */
    formSpecialization: string;
    /** Whether this dossier is the viewer's own. */
    isSelf: boolean;
    /** Whether the ladder lets the viewer change this person's bundle at all. */
    canChangeRole: boolean;
    /** The bundle the chosen post hands out, or null when it hands out none. */
    postBundleCode: string | null;
    /** Whether the person is already on the bundle their post hands out. */
    rightsMatchPost: boolean;
    /** Whether the viewer may hand out that bundle in particular. */
    canApplyPostBundle: boolean;
    roleLabelOf: (code: string) => string;
    roleOptions: SelectOption[];
    showOtherRights: boolean;
    onToggleOtherRights: () => void;
    onRoleChange: (code: string) => void;
    isRoleChanging: boolean;
    /** Whether this person's bundle signs in with a password rather than a code. */
    signsInWithPassword: boolean;
    /** Opens the form that asks for the person's current password first. */
    onChangePassword: () => void;
    /** Whether the viewer is «Керівник» or «Програміст» — the server checks too. */
    canResetPassword: boolean;
    onResetPassword: () => void;
    isResettingPassword: boolean;
}

/**
 * Access rights, not the trade, and normally not a decision at all: the post
 * carries a set of rights and the person wears it. The full ladder is one click
 * away for the one solderer who is also a foreman. The Select offers only roles
 * the viewer may hand out (the server enforces the same ladder); below the top
 * tier the section turns read-only for a peer or superior.
 *
 * Promoting somebody with no password, or no Telegram, is allowed and always
 * was the point: both are demanded at their first login, which is where
 * refusing them actually keeps anybody out. Since 28.08.2026 nobody hands a
 * password over either — the person types one in themselves at that login — so
 * the buttons below are repairs, not steps in the promotion.
 *
 * Presentational: every rule is decided in WorkerDossierModal and arrives here
 * already answered, so this file cannot disagree with the server about who may
 * hand out what.
 */
export default function DossierRights({
    roleCode,
    formSpecialization,
    isSelf,
    canChangeRole,
    postBundleCode,
    rightsMatchPost,
    canApplyPostBundle,
    roleLabelOf,
    roleOptions,
    showOtherRights,
    onToggleOtherRights,
    onRoleChange,
    isRoleChanging,
    signsInWithPassword,
    onChangePassword,
    canResetPassword,
    onResetPassword,
    isResettingPassword,
}: DossierRightsProps) {
    return (
        <div className="mt-6 rounded-lg border border-line-strong bg-surface-raised/40 p-4 transition-colors hover:border-accent/50">
            <span className="mb-2 inline-flex items-center gap-2 text-sm font-semibold">
                <UserCog size={16} aria-hidden="true" />
                Права доступу
            </span>
            {canChangeRole ? (
                <>
                    <p className="text-sm font-semibold text-ink">
                        {rightsMatchPost
                            ? `Права: за посадою — ${roleLabelOf(roleCode)}`
                            : `Права: ${roleLabelOf(roleCode)}`}
                    </p>
                    {!rightsMatchPost && postBundleCode && (
                        <p className="mt-1 text-xs text-ink-muted">
                            {/* One template string, not three JSX children:
                                a sentence split across text nodes is a
                                sentence a screen reader reads in pieces. */}
                            {`Посада «${getRoleLabel(formSpecialization)}» за замовчуванням дає «${roleLabelOf(postBundleCode)}».`}
                        </p>
                    )}
                    <div className="mt-2 flex flex-wrap gap-2">
                        {!rightsMatchPost && postBundleCode && canApplyPostBundle && (
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={isRoleChanging}
                                onClick={() => onRoleChange(postBundleCode)}
                            >
                                Застосувати права посади
                            </Button>
                        )}
                        <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            onClick={onToggleOtherRights}
                        >
                            {showOtherRights ? 'Згорнути' : 'Інші права…'}
                        </Button>
                    </div>
                    {showOtherRights && (
                        <>
                            <Select
                                selectSize="sm"
                                className="mt-3 font-semibold"
                                value={roleCode}
                                disabled={isRoleChanging}
                                options={roleOptions}
                                onChange={(e) => onRoleChange(e.target.value)}
                            />
                            <p className="mt-2 text-xs text-ink-muted">
                                {isSelf
                                    ? 'Це ваш профіль: собі можна призначити лише роль того самого рівня — знизити або підвищити її може лише інший керівник. Після зміни вашу сесію буде завершено.'
                                    : 'Права окремо від посади — для людини, яка виконує ще й іншу роботу. Посада вгорі лишається професією у звітах. Після зміни активну сесію людини буде завершено.'}
                            </p>
                        </>
                    )}

                    {/* Two doors, and which one is right depends on whether the
                        person still knows their password. Neither is offered on
                        your own dossier: the server refuses both there, and your
                        own password is changed in your own cabinet. */}
                    {!isSelf && signsInWithPassword && (
                        <div className="mt-3 flex flex-col gap-3 border-t border-line pt-3">
                            <div>
                                <Button
                                    type="button"
                                    size="sm"
                                    variant="outline"
                                    onClick={onChangePassword}
                                >
                                    <KeyRound size={16} aria-hidden="true" />
                                    Змінити пароль
                                </Button>
                                <p className="mt-2 text-xs text-ink-muted">
                                    Людина вводить свій поточний пароль, а потім новий. Активна
                                    сесія зберігається — виходити з акаунта не доведеться.
                                </p>
                            </div>
                            {canResetPassword && (
                                <div>
                                    <Button
                                        type="button"
                                        size="sm"
                                        variant="danger"
                                        isLoading={isResettingPassword}
                                        onClick={onResetPassword}
                                    >
                                        <ShieldAlert size={16} aria-hidden="true" />
                                        Скинути пароль
                                    </Button>
                                    <p className="mt-2 text-xs text-ink-muted">
                                        Якщо пароль забуто або скомпрометовано. Пароль зникає
                                        негайно, усі сесії людини завершуються, а новий вона
                                        придумає сама під час наступного входу.
                                    </p>
                                </div>
                            )}
                        </div>
                    )}
                </>
            ) : (
                <p className="text-sm text-ink-muted">
                    {roleLabelOf(roleCode)} — роль, рівну вашій або вищу, може змінити лише вищий
                    керівник.
                </p>
            )}
        </div>
    );
}
