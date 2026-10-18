/**
 * «Версія 1.02.07» at the bottom of the panel («Ю», decision 2) — for
 * everybody who has the panel, small and not a link: it answers «which
 * version am I looking at» when somebody reports a problem, nothing more.
 * Nothing at all until the server has said its version.
 */
export default function VersionLine({ version }: { version: string | undefined }) {
    if (!version) return null;
    return <p className="m-0 mt-8 text-xs text-ink-subtle">{`Версія ${version}`}</p>;
}
