/**
 * Who hands a person their way into a table: «Пароль для входу за столом»,
 * «Бейдж для входу за столом» and «Бейджі на A4…». Two rights at once, the
 * pair the server asks (`_keeps_table_sign_in` in `api/routers/admin.py`,
 * «Ж-16c»): HR registers people without the panel's door, and the table's
 * sign-in means are the floor's, not hers (owner, 19.12.2026).
 */
export function mayHandOutTableSignIn(can: (right: string) => boolean): boolean {
    return can('register_workers') && can('access_control_panel');
}
