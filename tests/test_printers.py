

def test_an_old_user_config_folder_alone_is_not_read_and_says_so_once(tmp_path, monkeypatch, capsys):
    from maceff_agentcad import printers
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(printers, "_HINTED", False)
    (tmp_path / "agentcad").mkdir()
    (tmp_path / "agentcad" / "printers.toml").write_text('[printers.old]\nprocess = "fdm"\nbuild_volume = [1, 2, 3]\n')
    assert printers.user_config_dir() == tmp_path / "maceff-agentcad"
    assert "old" not in printers.registry()
    err = capsys.readouterr().err
    assert err.count(str(tmp_path / "agentcad")) == 1 and str(tmp_path / "maceff-agentcad") in err


def test_with_the_new_folder_present_the_old_one_says_nothing(tmp_path, monkeypatch, capsys):
    from maceff_agentcad import printers
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(printers, "_HINTED", False)
    (tmp_path / "agentcad").mkdir()
    (tmp_path / "maceff-agentcad").mkdir()
    printers.registry()
    assert capsys.readouterr().err == ""
