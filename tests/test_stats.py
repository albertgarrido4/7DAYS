from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sevendays_bot.domain.stats import HordeStats, PlayerRegistry

from .conftest import player

START = datetime(2026, 7, 13, 22, 0, tzinfo=UTC)
END = START + timedelta(hours=6)


def test_score_is_the_delta_not_the_absolute_counter():
    stats = HordeStats(day=7, started_at=START, seed={"x": player("Albert", kills=1000)})
    stats.observe(player("Albert", kills=1055))

    report = stats.build_report(END)
    assert report.scores[0].kills == 55  # no 1055
    assert not report.partial


def test_ranking_is_sorted_by_kills():
    seed = {
        "Steam_1": player("Albert", eid=1, kills=0),
        "Steam_2": player("Marta", eid=2, kills=0),
        "Steam_3": player("Nil", eid=3, kills=0),
    }
    stats = HordeStats(day=7, started_at=START, seed=seed)
    stats.observe(player("Albert", eid=1, kills=40))
    stats.observe(player("Marta", eid=2, kills=90))
    stats.observe(player("Nil", eid=3, kills=65))

    report = stats.build_report(END)
    assert [s.name for s in report.scores] == ["Marta", "Nil", "Albert"]
    assert report.mvp.name == "Marta"
    assert report.total_kills == 195


def test_deaths_are_also_a_delta():
    stats = HordeStats(day=7, started_at=START, seed={"a": player(kills=10, deaths=3)})
    stats.observe(player(kills=10, deaths=7))

    assert stats.build_report(END).scores[0].deaths == 4


def test_negative_delta_is_clamped_to_zero():
    """El contador puede bajar (wipe del save, id reciclado). Antes un 0 que un número absurdo."""
    stats = HordeStats(day=7, started_at=START, seed={"a": player(kills=500)})
    stats.observe(player(kills=12))

    assert stats.build_report(END).scores[0].kills == 0


def test_mvp_is_none_when_nobody_killed_anything():
    stats = HordeStats(day=7, started_at=START, seed={"a": player(kills=500)})
    stats.observe(player(kills=500))

    report = stats.build_report(END)
    assert report.mvp is None
    assert report.total_kills == 0


def test_seed_is_rekeyed_off_the_entry_not_the_mapping():
    """Regresión: si el seed llega indexado por otra cosa (nombre, id de entidad), el baseline
    nunca casaría con las observaciones y TODOS los scores saldrían 0 — silenciosamente."""
    stats = HordeStats(day=7, started_at=START, seed={"clave_equivocada": player(kills=1000)})
    stats.observe(player(kills=1055))

    assert stats.build_report(END).scores[0].kills == 55


def test_no_seed_means_partial():
    stats = HordeStats(day=7, started_at=START, seed=None)
    assert stats.partial


def test_empty_seed_is_not_partial():
    """"No había nadie conectado" es un hecho; "no tengo baseline" es una incógnita."""
    stats = HordeStats(day=7, started_at=START, seed={})
    assert not stats.partial


def test_report_duration():
    stats = HordeStats(day=7, started_at=START, seed={})
    assert stats.build_report(END).duration == timedelta(hours=6)


def test_registry_keys_by_platform_id_so_renames_dont_split_a_player():
    registry = PlayerRegistry()
    assert not registry.has_data

    registry.update(player("Albert", eid=1, kills=10, pltfmid="Steam_X"))
    registry.update(player("AlbertGG", eid=1, kills=20, pltfmid="Steam_X"))  # se cambió el nick

    assert registry.has_data
    snapshot = registry.snapshot()
    assert list(snapshot) == ["Steam_X"]
    assert snapshot["Steam_X"].name == "AlbertGG"
    assert snapshot["Steam_X"].zombie_kills == 20
