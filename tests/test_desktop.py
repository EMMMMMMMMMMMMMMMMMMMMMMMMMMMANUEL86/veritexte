import time

import httpx

from veritexte.desktop import LocalServer, self_check


def test_local_server_is_protected_and_works(tmp_path):
    server = LocalServer(tmp_path / "data", providers=[], embedder=False, lm=False)
    server.start()
    try:
        assert self_check(server) == []
        assert httpx.get(f"{server.base}/api/sante").status_code == 401  # sans jeton
        assert httpx.get(f"{server.base}/api/sante", params={"jeton": "faux"}).status_code == 401
        assert httpx.get(f"{server.base}/api/sante", params={"jeton": server.token}).status_code == 200
        # Une page web malveillante qui fait pointer son nom de domaine vers 127.0.0.1 est refusée.
        rebinding = httpx.get(f"{server.base}/", headers={"Host": "attaquant.example"})
        assert rebinding.status_code == 400
        assert httpx.get(f"{server.base}/").status_code == 200  # l'interface elle-même est publique
        assert server.idle_for() < 5
        time.sleep(0.3)
        assert server.idle_for() >= 0.3
    finally:
        server.stop()
    assert not server.thread.is_alive()


def test_cli_dispatches_pc_options(tmp_path, capsys):
    from veritexte.cli import main

    assert main(["pc", "--verifier", "--donnees", str(tmp_path / "d")]) == 0
    assert "tout fonctionne" in capsys.readouterr().out
