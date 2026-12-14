from __future__ import annotations

from typing import Any


def zjednot_zonu_semafora(
    ekon: dict[str, Any] | None,
    ma_vyplneny_ciel: bool,
    ma_realnu_vynimku: bool,
    potvrdena_vynimka: bool,
    zona_cervena: str = "ČERVENÁ",
    zona_oranzova: str = "ORANŽOVÁ",
    zona_zlta: str = "ŽLTÁ",
) -> tuple[str, str]:
    """Vráti zjednotený názov zóny a odznak pre UI aj log rozhodnutí."""
    data = ekon if isinstance(ekon, dict) else {}
    je_kriza = bool(data.get("je_kriza"))

    if not ma_vyplneny_ciel and not je_kriza:
        return zona_oranzova, "🟠"
    if je_kriza or (ma_realnu_vynimku and not potvrdena_vynimka):
        return zona_cervena, "🔴"

    zona_z_dirigenta = str((data.get("semafor") or {}).get("zona") or zona_zlta).strip()
    if zona_z_dirigenta == zona_cervena and not ma_realnu_vynimku:
        zona_z_dirigenta = zona_zlta
    if zona_z_dirigenta == "ZELENÁ":
        return "ZELENÁ", "🟢"
    if zona_z_dirigenta == zona_oranzova:
        return zona_oranzova, "🟠"
    return zona_zlta, "🟡"


def rendruj_sondar_alebo_modul(modul: Any, conductor: Any) -> None:
    """Spustí render() modulu dopytov (Sondár) s podporou voliteľného argumentu conductor."""
    if modul is None or not hasattr(modul, "render"):
        raise RuntimeError("Modul dopyty_modul.render() nie je načítaný.")
    try:
        modul.render(conductor=conductor)
    except TypeError:
        modul.render()