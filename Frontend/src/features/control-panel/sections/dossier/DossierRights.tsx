import { KeyRound, UserCog } from 'lucide-react';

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
    onIssuePassword: () => void;
    isIssuingPassword: boolean;
}

/**
 * Access rights, not the trade, and normally not a decision at all: the post
 * carries a set of rights and the person wears it. The full ladder is one click
 * away for the one solderer who is also a foreman. The Select offers only roles
 * the viewer may hand out (the server enforces the same ladder); below the top
 * tier the section turns read-only for a peer or superior.
 *
 * Promoting somebody with no Telegram is allowed and always was the point —
 * what they lack is a password, and the step below issues one. Telegram is then
 * demanded at their first login, which is where refusing it actually keeps
 * anybody out.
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
    onIssuePassword,
    isIssuingPassword,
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

                    {/* A forgotten temporary password has no recovery — it is
                        shown once and stored as bcrypt — so the only repair is
                        a new one. Not offered on your own dossier: the server
                        refuses it there, and the place to change your own is
                        your own cabinet. */}
                    {!isSelf && signsInWithPassword && (
                        <div className="mt-3 border-t border-line pt-3">
                            <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                isLoading={isIssuingPassword}
                                onClick={onIssuePassword}
                            >
                                <KeyRound size={16} aria-hidden="true" />
                                Видати тимчасовий пароль
                            </Button>
                            <p className="mt-2 text-xs text-ink-muted">
                                Якщо людина забула пароль або ще не отримала його. Старий перестане
                                діяти, активну сесію буде завершено.
                            </p>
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
