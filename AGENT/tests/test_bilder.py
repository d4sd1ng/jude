from __future__ import annotations

from unittest.mock import patch

import pytest

from tools import bilder


def test_bild_anpassen_lehnt_fehlende_datei_ab():
    with pytest.raises(ValueError, match="existiert nicht"):
        bilder.bild_anpassen("austausch/an-team/vorlagen/nurovelle/karussell/empty_green/999.png",
                             "irgendwas")


def test_bild_anpassen_liest_die_datei_und_ruft_edit_mit_opaque_auf(tmp_path):
    """bild_anpassen() ist fuer die vorbereiteten Karussell-Hintergruende
    gedacht - das Bild muss als opaque (nicht transparent) bearbeitet werden,
    sonst geht der wiederverwendete Hintergrund verloren (siehe
    services/images.py, edit()-Kommentar zu 'background'). Ein absoluter Pfad
    wird direkt verwendet, ohne gegen JUDE_DIR aufzuloesen."""
    bild = tmp_path / "3.png"
    bild.write_bytes(b"echte-bild-bytes")

    with patch.object(bilder._images, "edit") as mock_edit:
        mock_edit.return_value = {"path": str(tmp_path / "out.png")}
        ergebnis = bilder.bild_anpassen(str(bild), "mach es dunkler")

    mock_edit.assert_called_once()
    args, kwargs = mock_edit.call_args
    assert args[0] == b"echte-bild-bytes"
    assert args[1] == "mach es dunkler"
    assert kwargs["background"] == "opaque"
    assert ergebnis["path"].endswith("out.png")
