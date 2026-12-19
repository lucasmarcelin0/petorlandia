import re
from datetime import date, timedelta
from io import BytesIO
import itertools
from types import SimpleNamespace

import pytest
from PIL import Image
from services import vacina_pmo_service
from services.vacina_pmo_service import (
    add_vacina_pmo_visit_animal,
    append_vacina_pmo_visit_note,
    PMO_ANIMAL_NAMES_COLUMN,
    PMO_ATTENDED_BY_COLUMN,
    PMO_CATS_COLUMN,
    PMO_CATS_VACCINATED_COLUMN,
    PMO_DOGS_COLUMN,
    PMO_DOGS_VACCINATED_COLUMN,
    PMO_NOTE_COLUMN,
    PMO_VISIT_ANIMALS_MAX,
    PMO_REQUEST_HEADERS,
    list_vacina_pmo_sheets,
    normalize_pmo_request_address,
    get_vacina_pmo_public_visit,
    get_saved_vacina_pmo_rows,
    get_vacina_pmo_video_items,
    optimize_vacina_pmo_route,
    preview_vacina_pmo_route,
    parse_vacina_pmo_rows,
    persist_vacina_pmo_rows,
    reconcile_pmo_request_sheets,
    save_vacina_pmo_evaluation,
    submit_vacina_pmo_request,
    undo_last_vacina_pmo_route_optimization,
    update_vacina_pmo_animal_status,
    update_vacina_pmo_visit_attended_by,
)
from extensions import db
from models import Animal, PmoRouteOptimizationBackup, PmoVaccinationVisit, Species, User, Vacina


class _FakeSheetsService:
    def __init__(self, sheet_values=None):
        self.updates = []
        self.batch_updates = []
        self.sheet_values = sheet_values or []

    def spreadsheets(self):
        return self

    def values(self):
        return self

    def update(self, *, spreadsheetId, range, valueInputOption, body):
        call = {
            "spreadsheetId": spreadsheetId,
            "range": range,
            "valueInputOption": valueInputOption,
            "body": body,
        }
        self.updates.append(call)
        if range.endswith("!A:T"):
            self.sheet_values = body.get("values", [])
        else:
            import re

            match = re.search(r"!A(\d+):R\1$", range)
            if match:
                row_number = int(match.group(1))
                while len(self.sheet_values) < row_number:
                    self.sheet_values.append([])
                current_tail = self.sheet_values[row_number - 1][18:]
                self.sheet_values[row_number - 1] = (body.get("values") or [[]])[0] + current_tail
        return self

    def get(self, *, spreadsheetId, range, **kwargs):
        if range.endswith("!A:R"):
            return _FakeSheetsExecute({"values": [row[:18] for row in self.sheet_values]})
        return _FakeSheetsExecute({"values": self.sheet_values})

    def batchUpdate(self, *, spreadsheetId, body):
        call = {"spreadsheetId": spreadsheetId, "body": body}
        self.batch_updates.append(call)
        return self

    def execute(self):
        return {}


@pytest.fixture(autouse=True)
def _confirma_identidade_nos_testes_de_gravacao(monkeypatch):
    # Este fake antigo só registra escritas e não representa as linhas lidas.
    # A conferência real é coberta com leituras explícitas no teste de espelho.
    original = vacina_pmo_service._pmo_sheet_row_matches_visit
    def check(service, visit, title):
        if isinstance(service, _FakeSheetsService) and not service.sheet_values:
            return True
        return original(service, visit, title)
    monkeypatch.setattr(vacina_pmo_service, "_pmo_sheet_row_matches_visit", check)


class _FakeSheetsExecute:
    def __init__(self, payload):
        self.payload = payload

    def execute(self):
        return self.payload


def test_pmo_reads_date_named_sheet_by_gid_without_a1_title(monkeypatch):
    class FakeService:
        def __init__(self):
            self.request = None

        def spreadsheets(self):
            return self

        def values(self):
            return self

        def batchGetByDataFilter(self, *, spreadsheetId, body):
            self.request = {"spreadsheetId": spreadsheetId, "body": body}
            return _FakeSheetsExecute(
                {
                    "valueRanges": [
                        {
                            "valueRange": {
                                "values": [
                                    ["Tutor", "", "", "", "", "16999999999", "", "1", "0", "Lua"]
                                ]
                            }
                        }
                    ]
                }
            )

    service = FakeService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: service)
    monkeypatch.setenv(
        "PMO_VACCINE_SHEET_URL",
        "https://docs.google.com/spreadsheets/d/test-sheet-id/edit",
    )

    result = vacina_pmo_service.sync_vacina_pmo_sheet(
        sheet_gid="2076484491",
        sheet_title="18/06/2026",
    )

    assert result.sheet_range == "'18/06/2026'!A:T"
    assert result.rows[0]["tutor"] == "Tutor"
    assert service.request == {
        "spreadsheetId": "test-sheet-id",
        "body": {
            "dataFilters": [
                {
                    "gridRange": {
                        "sheetId": 2076484491,
                        "startColumnIndex": 0,
                        "endColumnIndex": 20,
                    }
                }
            ],
            "majorDimension": "ROWS",
        },
    }


def test_parse_vacina_pmo_rows_ignores_summaries_and_dates_as_counts():
    rows = [
        [
            "Nome completo do tutor",
            "Endereço",
            "Número da casa",
            "Complemento",
            "Bairro",
            "Telefone",
            "Telefone 2",
            "Quantidade de cachorros para vacinar.",
            "Quantidade de gatos para vacinar",
            "Nome do(s) animal(is)",
            "Observação:",
            "Data Vacina",
            "Cão",
            "Gato",
            "Nome",
            "Column 16",
            "Data",
            "Turno",
        ],
        [
            "Bruno Henrique",
            "Rua 20",
            "1107",
            "Casa 73",
            "Jardim Benini",
            "16992928199",
            "16991134357",
            "1",
            "0",
            "Lunna",
            "Remarcar se ausente",
            "",
            "",
            "",
            "",
            "",
            "28/05/2026",
            "Manhã",
        ],
        ["", "", "", "", "", "", "", "10", "0", "", "", "", "0", "0"],
        ["", "", "", "", "Manhã 14:30 as 17:00", "", "", "", "", "", "", "", "", "", "", "", "28/05/2026", "Perdas"],
        ["", "", "", "", "", "", "", "", "", "", "", "", "Sobras", "", "0"],
    ]

    parsed = parse_vacina_pmo_rows(rows)

    assert len(parsed) == 1
    assert parsed[0]["tutor"] == "Bruno Henrique"
    assert parsed[0]["dogs"] == 1
    assert parsed[0]["cats"] == 0
    assert parsed[0]["date"] == "2026-05-28"
    assert parsed[0]["shift"] == "Manha"
    assert parsed[0]["animals"] == [{"name": "Lunna", "species": "cao", "status": "pendente"}]


def test_normalize_pmo_request_address_splits_pasted_full_address():
    normalized = normalize_pmo_request_address({
        "address_street": "Rua 20, 1107, Cond.torino casa 73, Jardim Benini",
        "address_number": "",
        "address_complement": "",
        "address_neighborhood": "",
    })

    assert normalized["street"] == "Rua 20"
    assert normalized["number"] == "1107"
    assert normalized["complement"] == "Cond.torino casa 73"
    assert normalized["neighborhood"] == "Jardim Benini"
    assert normalized["full"] == "Rua 20, 1107, Cond.torino casa 73, Jardim Benini"


def test_parse_vacina_pmo_rows_splits_partial_house_animals():
    rows = [
        [
            "Daiana Maria da Silva",
            "Rua 08",
            "1395",
            "",
            "Jardim boa vista",
            "99169-2393",
            "99308-0634",
            "2",
            "2",
            "Lupy e Luma",
            "",
            "",
            "",
            "",
            "",
            "",
            "28/05/2026",
            "Tarde",
        ],
    ]

    parsed = parse_vacina_pmo_rows(rows)

    assert len(parsed) == 1
    assert parsed[0]["dogs"] == 2
    assert parsed[0]["cats"] == 2
    assert [animal["name"] for animal in parsed[0]["animals"]] == [
        "Lupy",
        "Luma",
        "Gato 1",
        "Gato 2",
    ]


def test_parse_vacina_pmo_rows_does_not_split_conjunction_inside_description():
    # Regressão: a tutora descreveu os 2 gatos como
    # "Branca (mais nova e braba) Princesa (mais velha e calma)". O " e " dentro
    # dos parênteses NÃO pode virar separador, ou apareceriam 3 animais fantasmas
    # e a visita ficaria "parcial" (amarela) mesmo todos vacinados.
    rows = [
        [
            "Dulcineia Alves da Silva Pereira",
            "Avenida D.",
            "1384",
            "Casa.",
            "Jardim Boa Vista",
            "99998-4368",
            "99998-0634",
            "0",
            "2",
            "Branca (mais nova e braba) Princesa (mais velha e calma)",
            "",
            "",
            "",
            "",
            "",
            "",
            "03/06/2026",
            "Tarde",
        ],
    ]

    parsed = parse_vacina_pmo_rows(rows)

    assert len(parsed) == 1
    assert parsed[0]["dogs"] == 0
    assert parsed[0]["cats"] == 2
    # A contagem oficial (2 gatos) manda: exatamente 2 animais, sem fantasmas.
    assert len(parsed[0]["animals"]) == 2
    assert all(animal["species"] == "gato" for animal in parsed[0]["animals"])


def test_parse_vacina_pmo_rows_caps_animals_to_official_count():
    # Mesmo que o texto livre produza nomes demais (vírgula dentro da descrição),
    # a quantidade informada na planilha limita o número de animais.
    rows = [
        [
            "Fulano de Tal",
            "Rua X",
            "10",
            "",
            "Centro",
            "16999990000",
            "",
            "1",
            "0",
            "Rex, o grande, valente",
            "",
            "",
            "",
            "",
            "",
            "",
            "01/06/2026",
            "Manhã",
        ],
    ]

    parsed = parse_vacina_pmo_rows(rows)

    assert len(parsed) == 1
    assert len(parsed[0]["animals"]) == 1
    assert parsed[0]["animals"][0]["species"] == "cao"


def test_parse_vacina_pmo_rows_reads_request_date_column():
    rows = [
        [
            "5/29/2026",
            "Leni Maria Mendes",
            "Alameda 22",
            "1921",
            "",
            "Jardim sao Joao",
            "16994597803",
            "16993080634",
            "2",
            "0",
            "Luther e bela",
            "Eles nao sao bravo mas exige focinheira",
            "",
            "",
            "",
            "",
            "",
            "5/29/2026",
            "Manha",
        ],
    ]

    parsed = parse_vacina_pmo_rows(rows)

    assert len(parsed) == 1
    assert parsed[0]["tutor"] == "Leni Maria Mendes"
    assert parsed[0]["requestedDate"] == "2026-05-29"
    assert parsed[0]["date"] == "2026-05-29"
    assert parsed[0]["dogs"] == 2
    assert [animal["name"] for animal in parsed[0]["animals"]] == ["Luther", "bela"]


def test_pmo_address_queries_try_google_like_variants():
    queries = vacina_pmo_service._pmo_address_queries(
        "Avenida H 792 - (Avenida 23 205 - antigo), 792, Casa da esquina, Gruta"
    )

    joined = "\n".join(queries)
    assert "Orlândia, SP, Brasil" in joined
    assert "Gruta" in joined
    assert "Avenida H 792" in joined
    assert any("Gruta, Orlândia" in query for query in queries)


def test_pmo_extract_best_nominatim_coords_prefers_orlandia_bounds():
    payload = [
        {"lat": "-23.55", "lon": "-46.63", "display_name": "Rua 1, São Paulo, Brasil"},
        {"lat": "-20.7166", "lon": "-47.8614", "display_name": "Rua 1, Orlândia, São Paulo, Brasil"},
    ]

    assert vacina_pmo_service._pmo_extract_best_nominatim_coords(payload) == (-20.7166, -47.8614)


def test_pmo_sync_persists_and_preserves_animal_status(app):
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 2,
        "cats": 0,
        "animals": [
            {"name": "Lua", "species": "cao", "status": "pendente"},
            {"name": "Babi", "species": "cao", "status": "pendente"},
        ],
        "note": "",
        "requestedDate": "2026-05-25",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 2,
    }

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="sheet-test",
            sheet_gid="123",
            sheet_title="28/05/2026",
        )
        first_animal_id = saved[0]["animals"][0]["id"]
        update_vacina_pmo_animal_status(first_animal_id, "vacinado")

        row["note"] = "observacao atualizada na planilha"
        row["animals"][0]["status"] = "pendente"
        persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="sheet-test",
            sheet_gid="123",
            sheet_title="28/05/2026",
        )

        state = get_saved_vacina_pmo_rows(sheet_gid="123")
        token = PmoVaccinationVisit.query.filter_by(sheet_gid="123").first().public_token
        save_vacina_pmo_evaluation(
            token,
            5,
            "Equipe atenciosa",
            registration_rating=4,
            service_rating=5,
            information_rating=3,
            survey_rating=4,
        )
        evaluated_state = get_saved_vacina_pmo_rows(sheet_gid="123")

    # A observação vem da planilha; a linha do painel que ainda não chegou
    # nela (a gravação na aba não acontece no teste) continua.
    assert state["rows"][0]["note"].startswith("observacao atualizada na planilha | ")
    assert state["rows"][0]["note"].endswith(" - Lua: vacinado.")
    assert state["rows"][0]["requestedDate"] == "2026-05-25"
    assert state["rows"][0]["password"] == "PMOA9999"
    assert state["rows"][0]["animals"][0]["status"] == "vacinado"
    assert state["rows"][0]["status"] == "parcial"
    assert Animal.query.filter_by(name="Lua").first() is not None
    assert Vacina.query.filter_by(nome="Vacina Antirrábica", aplicada=True).first() is not None
    assert Vacina.query.filter_by(nome="Reforço Vacina Antirrábica", aplicada=False).first() is not None
    assert User.query.filter_by(phone="+5516999999999").first() is not None
    assert evaluated_state["rows"][0]["evaluationRating"] == 5
    assert evaluated_state["rows"][0]["evaluationRegistrationRating"] == 4
    assert evaluated_state["rows"][0]["evaluationServiceRating"] == 5
    assert evaluated_state["rows"][0]["evaluationInformationRating"] == 3
    assert evaluated_state["rows"][0]["evaluationSurveyRating"] == 4
    assert evaluated_state["rows"][0]["evaluationComment"] == "Equipe atenciosa"


def test_pmo_video_items_compile_week_and_month_without_private_visit_data(app):
    def video_row(day, name, source_row):
        return {
            "id": f"video-{source_row}",
            "status": "pendente",
            "tutor": f"Tutor {name}",
            "address": f"Rua do {name}, {source_row}",
            "phone1": f"551699900{source_row:04d}",
            "phone2": "",
            "dogs": 1,
            "cats": 0,
            "animals": [{"name": name, "species": "cao", "status": "pendente"}],
            "note": "",
            "date": day,
            "shift": "Manha",
            "password": f"PMOV{source_row:04d}",
            "certificateUrl": "",
            "sourceRow": source_row,
        }

    cases = [
        ("2026-08-24", "Lua", 101, "vacinado", True),
        ("2026-08-30", "Babi", 102, "vacinado", True),
        ("2026-08-31", "Thor", 103, "vacinado", True),
        ("2026-08-26", "Nina", 104, "pendente", True),
        ("2026-08-27", "Mel", 105, "vacinado", False),
    ]

    with app.app_context():
        for day, name, source_row, status, has_photo in cases:
            visit_payload = video_row(day, name, source_row)
            persist_vacina_pmo_rows(
                [visit_payload],
                spreadsheet_id="video-period-test",
                sheet_gid=f"video-{source_row}",
                sheet_title=date.fromisoformat(day).strftime("%d/%m/%Y"),
            )
            visit = PmoVaccinationVisit.query.filter_by(
                spreadsheet_id="video-period-test",
                source_row=source_row,
            ).one()
            visit.animals[0].status = status
            if has_photo:
                visit.animals[0].animal.image = f"https://bucket.example/{name.lower()}.jpg"
        db.session.commit()

        with app.test_request_context():
            week = get_vacina_pmo_video_items(period="week", reference_date="2026-08-27")
            month = get_vacina_pmo_video_items(period="month", reference_date="2026-08-27")

    assert week["date_start"] == "2026-08-24"
    assert week["date_end"] == "2026-08-30"
    assert week["dates_count"] == 2
    assert [item["name"] for item in week["items"]] == ["Lua", "Babi"]
    assert [item["name"] for item in month["items"]] == ["Lua", "Babi", "Thor"]
    assert all("tutor" not in item and "phone" not in item and "address" not in item for item in month["items"])
    assert all(item["imageProxyUrl"].startswith("/vacina-pmo/animal/") for item in month["items"])


def test_pmo_video_items_reject_invalid_period_and_reference_date(app):
    with app.app_context():
        with pytest.raises(ValueError, match="Período"):
            get_vacina_pmo_video_items(period="year", reference_date="2026-08-27")
        with pytest.raises(ValueError, match="Data de referência"):
            get_vacina_pmo_video_items(period="week", reference_date="27/08/2026")


def _pmo_login(client, user_id):
    with client.session_transaction() as session:
        session["_user_id"] = str(user_id)
        session["_fresh"] = True


def _test_image_file(format_name="JPEG"):
    stream = BytesIO()
    Image.new("RGB", (32, 24), color=(70, 130, 180)).save(stream, format=format_name)
    stream.seek(0)
    return stream


def test_pmo_animal_photo_upload_persists_image_url(app, client, monkeypatch):
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor Foto",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lua", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-06-18",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 2,
    }
    with app.app_context():
        admin = User(name="Admin Foto", email="admin-foto@example.com", role="admin")
        admin.set_password("senha")
        db.session.add(admin)
        persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="sheet-test",
            sheet_gid="photo-test",
            sheet_title="18/06/2026",
        )
        db.session.commit()
        admin_id = admin.id
        pmo_animal_id = PmoVaccinationVisit.query.filter_by(sheet_gid="photo-test").one().animals[0].id

    _pmo_login(client, admin_id)
    monkeypatch.setattr("app.upload_to_s3", lambda *_args, **_kwargs: "https://bucket.example/animals/lua.jpg")

    response = client.post(
        f"/vacina-pmo/animal/{pmo_animal_id}/photo",
        data={"photo": (_test_image_file(), "lua.jpg")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert response.get_json()["image_url"] == "https://bucket.example/animals/lua.jpg"
    # imageProxyUrl só é montada dentro de request context (url_for relativo).
    with app.test_request_context():
        state = get_saved_vacina_pmo_rows(sheet_gid="photo-test")
        assert state["rows"][0]["animals"][0]["imageUrl"] == "https://bucket.example/animals/lua.jpg"
        assert state["rows"][0]["animals"][0]["imageProxyUrl"].endswith(
            f"/vacina-pmo/animal/{pmo_animal_id}/photo-src"
        )

    image_bytes = _test_image_file().read()

    class _FakeImageResponse:
        headers = {"Content-Type": "image/jpeg"}
        content = image_bytes

        def raise_for_status(self):
            return None

    monkeypatch.setattr("security.url_safe.safe_fetch_url", lambda *_args, **_kwargs: _FakeImageResponse())
    photo_response = client.get(f"/vacina-pmo/animal/{pmo_animal_id}/photo-src")

    assert photo_response.status_code == 200
    assert photo_response.mimetype == "image/jpeg"
    assert photo_response.data == image_bytes


def test_pmo_animal_photo_rejects_invalid_file(app, client):
    with app.app_context():
        admin = User(name="Admin Foto", email="admin-foto-invalid@example.com", role="admin")
        admin.set_password("senha")
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    _pmo_login(client, admin_id)
    response = client.post(
        "/vacina-pmo/animal/999/photo",
        data={"photo": (BytesIO(b"not-an-image"), "arquivo.jpg")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    assert response.get_json()["message"] == "O arquivo selecionado não é uma foto válida."


def test_pmo_sync_relinks_when_sheet_row_changes_tutor_and_animals(app):
    first_row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Ana Carolina Pereira",
        "address": "Cond. Paris, 6, Jardim Morada do Sol",
        "phone1": "5516992978934",
        "phone2": "5516999678334",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lilica", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-05-30",
        "shift": "Manha",
        "password": "PMOA8934",
        "certificateUrl": "",
        "sourceRow": 4,
    }
    changed_row = {
        **first_row,
        "tutor": "Elis Regina Sestari",
        "phone1": "5516981436364",
        "phone2": "5516981436364",
        "dogs": 0,
        "cats": 2,
        "animals": [
            {"name": "Pretinho", "species": "gato", "status": "pendente"},
            {"name": "Th\u00e9o", "species": "gato", "status": "pendente"},
        ],
    }

    with app.app_context():
        persist_vacina_pmo_rows(
            [first_row],
            spreadsheet_id="sheet-test",
            sheet_gid="123",
            sheet_title="30/05/2026",
        )
        ana = User.query.filter_by(name="Ana Carolina Pereira").one()
        assert [animal.name for animal in ana.animals] == ["Lilica"]

        persist_vacina_pmo_rows(
            [changed_row],
            spreadsheet_id="sheet-test",
            sheet_gid="123",
            sheet_title="30/05/2026",
        )

        ana_animals = [animal.name for animal in ana.animals]
        elis = User.query.filter_by(name="Elis Regina Sestari").one()
        elis_animals = sorted(animal.name for animal in elis.animals)
        visit = PmoVaccinationVisit.query.filter_by(source_row=4).one()
        visit_tutor_name = visit.tutor_user.name
        linked_tutor_names = [animal.animal.owner.name for animal in visit.animals]

    assert ana_animals == ["Lilica"]
    assert elis_animals == ["Pretinho", "Th\u00e9o"]
    assert visit_tutor_name == "Elis Regina Sestari"
    assert linked_tutor_names == ["Elis Regina Sestari", "Elis Regina Sestari"]


def test_pmo_reuses_tutor_account_when_later_sheet_abbreviates_the_name(app):
    """Mesma tutora em outra campanha não pode virar uma segunda conta.

    A planilha é redigitada a cada dia de campanha; se a grafia do nome muda,
    o casamento por telefone+nome falhava e nascia outra conta no mesmo
    celular — deixando a tutora travada no login e no primeiro acesso.
    """
    base_row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Ana Marcia Pinheiro",
        "address": "Rua das Flores, 10, Centro",
        "phone1": "5516988013003",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Bolinha", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-05-29",
        "shift": "Manha",
        "password": "PMOY3003",
        "certificateUrl": "",
        "sourceRow": 4,
    }
    later_row = {
        **base_row,
        "tutor": "Ana marcia da costa Pinheiro",
        "dogs": 2,
        "animals": [
            {"name": "Bily", "species": "cao", "status": "pendente"},
            {"name": "Freed", "species": "cao", "status": "pendente"},
        ],
        "date": "2026-08-13",
    }

    with app.app_context():
        persist_vacina_pmo_rows(
            [base_row],
            spreadsheet_id="sheet-test",
            sheet_gid="maio",
            sheet_title="29/05/2026",
        )
        persist_vacina_pmo_rows(
            [later_row],
            spreadsheet_id="sheet-test",
            sheet_gid="agosto",
            sheet_title="13/08/2026",
        )

        contas = User.query.filter_by(phone="+5516988013003").all()
        visitas = PmoVaccinationVisit.query.order_by(PmoVaccinationVisit.id).all()
        tutor_ids = {visit.tutor_user_id for visit in visitas}

    assert len(contas) == 1
    assert len(visitas) == 2
    assert tutor_ids == {contas[0].id}


def test_pmo_keeps_separate_accounts_for_families_sharing_a_phone(app):
    agente_row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Maria Silva",
        "address": "Rua A, 1, Centro",
        "phone1": "5516988014004",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Rex", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-05-29",
        "shift": "Manha",
        "password": "PMOA4004",
        "certificateUrl": "",
        "sourceRow": 4,
    }
    vizinho_row = {
        **agente_row,
        "tutor": "Joao Silva",
        "address": "Rua A, 3, Centro",
        "animals": [{"name": "Mel", "species": "cao", "status": "pendente"}],
        "sourceRow": 5,
    }

    with app.app_context():
        persist_vacina_pmo_rows(
            [agente_row, vizinho_row],
            spreadsheet_id="sheet-test",
            sheet_gid="familias",
            sheet_title="29/05/2026",
        )

        nomes = sorted(user.name for user in User.query.filter_by(phone="+5516988014004").all())

    assert nomes == ["Joao Silva", "Maria Silva"]


def test_optimize_vacina_pmo_route_reorders_shift_in_sheet_and_state(app, monkeypatch):
    rows = [
        {
            "id": "sheet-1",
            "status": "pendente",
            "tutor": "Tutor Longe",
            "address": "Rua Longe, 30, Centro",
            "phone1": "5516999999991",
            "phone2": "",
            "dogs": 1,
            "cats": 0,
            "animals": [{"name": "Longe", "species": "cao", "status": "pendente"}],
            "note": "",
            "date": "2026-05-28",
            "shift": "Manha",
            "password": "PMOA9991",
            "certificateUrl": "",
            "sourceRow": 2,
        },
        {
            "id": "sheet-2",
            "status": "pendente",
            "tutor": "Tutor Perto",
            "address": "Rua Perto, 10, Centro",
            "phone1": "5516999999992",
            "phone2": "",
            "dogs": 1,
            "cats": 0,
            "animals": [{"name": "Perto", "species": "cao", "status": "pendente"}],
            "note": "",
            "date": "2026-05-28",
            "shift": "Manha",
            "password": "PMOA9992",
            "certificateUrl": "",
            "sourceRow": 3,
        },
        {
            "id": "sheet-3",
            "status": "pendente",
            "tutor": "Tutor Meio",
            "address": "Rua Meio, 20, Centro",
            "phone1": "5516999999993",
            "phone2": "",
            "dogs": 1,
            "cats": 0,
            "animals": [{"name": "Meio", "species": "cao", "status": "pendente"}],
            "note": "",
            "date": "2026-05-28",
            "shift": "Manha",
            "password": "PMOA9993",
            "certificateUrl": "",
            "sourceRow": 4,
        },
        {
            "id": "sheet-4",
            "status": "pendente",
            "tutor": "Tutor Tarde",
            "address": "Rua Tarde, 40, Centro",
            "phone1": "5516999999994",
            "phone2": "",
            "dogs": 1,
            "cats": 0,
            "animals": [{"name": "Tarde", "species": "cao", "status": "pendente"}],
            "note": "",
            "date": "2026-05-28",
            "shift": "Tarde",
            "password": "PMOA9994",
            "certificateUrl": "",
            "sourceRow": 5,
        },
    ]
    def sheet_row(tutor, street, number, neighborhood, animal, date, shift, tail):
        row = [tutor, street, number, "", neighborhood, "16999999999", "", 1, 0, animal, "", "", "", "", "", "", date, shift]
        return row + tail

    fake_service = _FakeSheetsService([
        ["Nome completo do tutor", "Endereço"],
        sheet_row("Tutor Longe", "Rua Longe", "30", "Centro", "Longe", "28/05/2026", "Manhã", ["whatsapp-longe-1", "whatsapp-longe-2"]),
        sheet_row("Tutor Perto", "Rua Perto", "10", "Centro", "Perto", "28/05/2026", "Manhã", ["whatsapp-perto-1", "whatsapp-perto-2"]),
        sheet_row("Tutor Meio", "Rua Meio", "20", "Centro", "Meio", "28/05/2026", "Manhã", ["whatsapp-meio-1", "whatsapp-meio-2"]),
        sheet_row("Tutor Tarde", "Rua Tarde", "40", "Centro", "Tarde", "28/05/2026", "Tarde", ["whatsapp-tarde-1", "whatsapp-tarde-2"]),
    ])
    coords = {
        "Rua Perto, 10, Centro": (0.0, 1.0),
        "Rua Meio, 20, Centro": (0.0, 2.0),
        "Rua Longe, 30, Centro": (0.0, 3.0),
    }
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service)
    monkeypatch.setattr(vacina_pmo_service, "_pmo_route_origin_coords", lambda: (0.0, 0.0))
    monkeypatch.setattr(vacina_pmo_service, "_pmo_geocode_address", lambda address: coords.get(address))

    with app.app_context():
        persist_vacina_pmo_rows(
            rows,
            spreadsheet_id="sheet-test",
            sheet_gid="123",
            sheet_title="28/05/2026",
        )
        preview = preview_vacina_pmo_route(sheet_gid="123", sheet_title="28/05/2026", shift="Manhã")
        assert [item["tutor"] for item in preview["preview"]] == ["Tutor Perto", "Tutor Meio", "Tutor Longe"]
        assert fake_service.updates == []

        result = optimize_vacina_pmo_route(sheet_gid="123", sheet_title="28/05/2026", shift="Manhã")

    morning = [row["tutor"] for row in result["rows"] if row["shift"] == "Manha"]
    assert morning == ["Tutor Perto", "Tutor Meio", "Tutor Longe"]
    assert result["optimized_count"] == 3
    assert result["unlocated_count"] == 0
    assert fake_service.sheet_values[1][0] == "Tutor Perto"
    assert fake_service.sheet_values[2][0] == "Tutor Meio"
    assert fake_service.sheet_values[3][0] == "Tutor Longe"
    assert fake_service.sheet_values[4][0] == "Tutor Tarde"
    assert fake_service.sheet_values[1][18:] == ["whatsapp-longe-1", "whatsapp-longe-2"]
    assert fake_service.sheet_values[2][18:] == ["whatsapp-perto-1", "whatsapp-perto-2"]
    assert fake_service.sheet_values[3][18:] == ["whatsapp-meio-1", "whatsapp-meio-2"]
    assert fake_service.sheet_values[4][18:] == ["whatsapp-tarde-1", "whatsapp-tarde-2"]
    assert all(not update["range"].endswith("!A:T") for update in fake_service.updates)

    with app.app_context():
        backup = PmoRouteOptimizationBackup.query.filter_by(sheet_gid="123", shift="Manha").first()
        assert backup is not None
        undo = undo_last_vacina_pmo_route_optimization(sheet_gid="123", sheet_title="28/05/2026", shift="Manhã")

    morning_after_undo = [row["tutor"] for row in undo["rows"] if row["shift"] == "Manha"]
    assert morning_after_undo == ["Tutor Longe", "Tutor Perto", "Tutor Meio"]
    assert fake_service.sheet_values[1][0] == "Tutor Longe"
    assert fake_service.sheet_values[2][0] == "Tutor Perto"
    assert fake_service.sheet_values[3][0] == "Tutor Meio"
    assert fake_service.sheet_values[1][18:] == ["whatsapp-longe-1", "whatsapp-longe-2"]


def test_submit_vacina_pmo_request_creates_local_pending_request(app, monkeypatch):
    class FakeExecute:
        def __init__(self, payload):
            self.payload = payload

        def execute(self):
            return self.payload

    class FakeSheetsService:
        def __init__(self):
            self.appended_body = None

        def spreadsheets(self):
            return self

        def values(self):
            return self

        def get(self, **kwargs):
            if kwargs.get("fields") == "sheets.properties":
                return FakeExecute({"sheets": [{"properties": {"title": "Solicitacoes", "sheetId": 321}}]})
            return FakeExecute({"values": [PMO_REQUEST_HEADERS]})

        def update(self, **kwargs):
            return FakeExecute({})

        def batchUpdate(self, **kwargs):
            return FakeExecute({})

        def append(self, **kwargs):
            self.appended_body = kwargs["body"]
            return FakeExecute({"updates": {"updatedRange": "'Solicitacoes'!A2:R2"}})

    fake_service = FakeSheetsService()
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        user = User(name="Bruno Henrique", email="bruno-pmo@example.com", phone="+5516999999999")
        user.set_password("PMOA9999")
        db.session.add(user)
        db.session.commit()

        result = submit_vacina_pmo_request({
            "tutor": "Bruno Henrique",
            "phone": "(16) 99999-9999",
            "address_street": "Rua 20, 1107, Cond.torino casa 73, Jardim Benini",
            "address_number": "",
            "address_complement": "",
            "address_neighborhood": "",
            "dogs": 1,
            "cats": 0,
            "animal_names": "Lunna",
            "shift": "Manha",
            "note": "Remarcar visita",
            "user_id": user.id,
        })

        visit = PmoVaccinationVisit.query.filter_by(tutor_user_id=user.id, sheet_title="Solicitacoes").one()

    appended = fake_service.appended_body["values"][0]
    assert appended[1:5] == ["Rua 20", "1107", "Cond.torino casa 73", "Jardim Benini"]
    assert appended[7:10] == ["1", "0", "Lunna"]
    assert result["public_token"]
    assert visit.address == "Rua 20, 1107, Cond.torino casa 73, Jardim Benini"
    assert visit.vaccine_date is None
    assert visit.public_token == result["public_token"]


class _FakeRequestSheetsService:
    """Planilha falsa que registra abas criadas e o destino do append."""

    def __init__(self, titles):
        self.titles = list(titles)
        self.created_titles = []
        self.append_range = ""

    def spreadsheets(self):
        return self

    def values(self):
        return self

    class _Execute:
        def __init__(self, payload):
            self.payload = payload

        def execute(self):
            return self.payload

    def get(self, **kwargs):
        if kwargs.get("fields") == "sheets.properties":
            return self._Execute(
                {
                    "sheets": [
                        {"properties": {"title": title, "sheetId": 100 + index}}
                        for index, title in enumerate(self.titles)
                    ]
                }
            )
        return self._Execute({"values": [PMO_REQUEST_HEADERS]})

    def update(self, **kwargs):
        return self._Execute({})

    def batchUpdate(self, **kwargs):
        for item in kwargs.get("body", {}).get("requests", []):
            title = item.get("addSheet", {}).get("properties", {}).get("title")
            if title:
                self.created_titles.append(title)
                self.titles.append(title)
        return self._Execute({})

    def append(self, **kwargs):
        self.append_range = kwargs["range"]
        sheet = kwargs["range"].split("!")[0].strip("'")
        return self._Execute({"updates": {"updatedRange": f"'{sheet}'!A2:R2"}})


def _submit_minimal_pmo_request(user_id):
    return submit_vacina_pmo_request({
        "tutor": "Bruno Henrique",
        "phone": "(16) 99999-9999",
        "address_street": "Rua 20",
        "address_number": "1107",
        "address_complement": "",
        "address_neighborhood": "Jardim Benini",
        "dogs": 1,
        "cats": 0,
        "animal_names": "Lunna",
        "shift": "Manha",
        "note": "",
        "user_id": user_id,
    })


def _pmo_request_user(email):
    user = User(name="Bruno Henrique", email=email, phone="+5516999999999")
    user.set_password("PMOA9999")
    db.session.add(user)
    db.session.commit()
    return user


@pytest.mark.parametrize(
    "existing_title",
    ["Solicitacoes de vacina", "Solicitações de Vacina", "Solicitacoes"],
)
def test_submit_vacina_pmo_request_reuses_existing_sheet(app, monkeypatch, existing_title):
    """Aba renomeada (ou com o nome antigo) continua recebendo as solicitações.

    Antes o app comparava o título ao pé da letra: qualquer renome fazia ele
    criar uma aba nova e vazia, e as solicitações sumiam da vista da equipe.
    """
    fake_service = _FakeRequestSheetsService([
        "Vacinação 2026",
        existing_title,
        "Solicitacoes Castracao",
    ])
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.delenv("PMO_VACCINE_REQUEST_SHEET_TITLE", raising=False)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        slug = "".join(ch for ch in existing_title.lower() if ch.isalnum())
        user = _pmo_request_user(f"bruno-{slug}@example.com")
        _submit_minimal_pmo_request(user.id)
        visit = PmoVaccinationVisit.query.filter_by(tutor_user_id=user.id).one()

    assert fake_service.created_titles == []
    assert fake_service.append_range.startswith(f"'{existing_title}'!")
    assert visit.sheet_title == existing_title


def test_submit_vacina_pmo_request_creates_sheet_only_when_missing(app, monkeypatch):
    fake_service = _FakeRequestSheetsService(["Vacinação 2026", "Solicitacoes Castracao"])
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.delenv("PMO_VACCINE_REQUEST_SHEET_TITLE", raising=False)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        user = _pmo_request_user("bruno-sem-aba@example.com")
        _submit_minimal_pmo_request(user.id)

    # Nunca reaproveita a aba de castração, que tem nome parecido e outras colunas.
    assert fake_service.created_titles == ["Solicitacoes de vacina"]
    assert fake_service.append_range.startswith("'Solicitacoes de vacina'!")


def _col_letter(index):
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def _col_index(letters):
    index = 0
    for char in letters:
        index = index * 26 + ord(char) - 64
    return index - 1


class _TableDetectingSheets:
    """Planilha falsa que escolhe o destino do append como o Google escolhe.

    O ``values().append`` procura a *última tabela* (bloco contíguo de células
    preenchidas) dentro da faixa pedida e escreve na linha seguinte a ela, a
    partir da primeira coluna do bloco. Uma célula vazia, fora de qualquer
    bloco, é escrita exatamente onde está.
    """

    def __init__(self, title, rows):
        self.title = title
        self.rows = [list(row) for row in rows]
        self.updates = []

    def spreadsheets(self):
        return self

    def values(self):
        return self

    class _Execute:
        def __init__(self, payload):
            self.payload = payload

        def execute(self):
            return self.payload

    def _filled(self, row, col):
        return row < len(self.rows) and col < len(self.rows[row]) and str(self.rows[row][col]).strip() != ""

    def _block(self, row, col):
        seen, stack = set(), [(row, col)]
        while stack:
            r, c = stack.pop()
            if (r, c) in seen or r < 0 or c < 0 or not self._filled(r, c):
                continue
            seen.add((r, c))
            stack.extend([(r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)])
        return seen

    def _write(self, row, col, values):
        while len(self.rows) <= row:
            self.rows.append([])
        line = self.rows[row]
        while len(line) < col + len(values):
            line.append("")
        line[col:col + len(values)] = values

    def get(self, **kwargs):
        if kwargs.get("fields") == "sheets.properties":
            return self._Execute({"sheets": [{"properties": {"title": self.title, "sheetId": 279}}]})
        rows = [list(row[:18]) for row in self.rows]
        if kwargs["range"].endswith("A1:R1"):
            rows = rows[:1]
        while rows and not any(str(cell).strip() for cell in rows[-1]):
            rows.pop()
        return self._Execute({"values": rows})

    def update(self, **kwargs):
        self.updates.append(kwargs["range"])
        start = kwargs["range"].split("!")[1].split(":")[0]
        letters = "".join(ch for ch in start if ch.isalpha())
        number = int("".join(ch for ch in start if ch.isdigit()))
        for offset, values in enumerate(kwargs["body"]["values"]):
            self._write(number - 1 + offset, _col_index(letters), list(values))
        return self._Execute({"updatedRange": kwargs["range"]})

    def batchUpdate(self, **kwargs):
        return self._Execute({})

    def append(self, **kwargs):
        faixa = kwargs["range"].split("!")[1]
        if ":" in faixa:
            # Faixa de colunas (ex.: A:R): vale o último bloco que ela alcança.
            first, last = (_col_index(part) for part in faixa.split(":"))
            blocks = [
                self._block(r, c)
                for r in range(len(self.rows))
                for c in range(first, last + 1)
                if self._filled(r, c)
            ]
            block = max(blocks, key=lambda b: (max(r for r, _ in b), min(c for _, c in b)))
            row = max(r for r, _ in block) + 1
            col = min(c for _, c in block)
        else:
            letters = "".join(ch for ch in faixa if ch.isalpha())
            row = int("".join(ch for ch in faixa if ch.isdigit())) - 1
            col = _col_index(letters)
            if self._filled(row, col):
                block = self._block(row, col)
                row = max(r for r, _ in block) + 1
                col = min(c for _, c in block)
        values = kwargs["body"]["values"]
        self.rows[row:row] = [[] for _ in values]  # INSERT_ROWS
        for offset, line in enumerate(values):
            self._write(row + offset, col, list(line))
        end = _col_letter(col + len(values[0]) - 1)
        return self._Execute({
            "updates": {
                "updatedRange": f"'{self.title}'!{_col_letter(col)}{row + 1}:{end}{row + len(values)}"
            }
        })


def test_submit_vacina_pmo_request_writes_from_column_a_despite_gaps(app, monkeypatch):
    """Inscrição nova sempre começa na coluna A, logo abaixo da última linha.

    Com uma linha vazia no meio da aba e as colunas de execução (L..O) vazias,
    o append sobre A:R escolhia o bloco P:R como "última tabela": a inscrição
    de uma tutora caiu em P5:AG5, o app não leu o número da linha e o registro
    local nem foi criado.
    """
    def pedido(nome):
        return [nome, "Rua 9", "990", "", "Centro", "16999990000", "", "1", "0", "Bela",
                "Turno preferencial: Manha", "", "", "", "", "03/09/2026 23:51:42",
                "PetOrlandia", "2"]

    fake_service = _TableDetectingSheets(
        "Solicitacoes de vacina",
        [PMO_REQUEST_HEADERS, pedido("Primeira Tutora"), [], pedido("Segunda Tutora")],
    )
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.delenv("PMO_VACCINE_REQUEST_SHEET_TITLE", raising=False)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        user_id = _pmo_request_user("bruno-lacuna@example.com").id
        _submit_minimal_pmo_request(user_id)
        visit = PmoVaccinationVisit.query.filter_by(tutor_user_id=user_id).one()
        source_row = visit.source_row

    linha = fake_service.rows[4]
    assert linha[0] == "Bruno Henrique"
    assert linha[16:18] == ["PetOrlandia", str(user_id)]
    assert len(linha) == 18  # nada escrito além da coluna R
    assert source_row == 5
    assert "'Solicitacoes de vacina'!P5" in fake_service.updates


class _FakeReconcileSheetsService:
    """Planilha falsa com abas e valores em memória, para a reconciliação."""

    def __init__(self, sheets):
        # sheets: {titulo: [linhas]}
        self.sheets = {title: [list(row) for row in rows] for title, rows in sheets.items()}
        self.cleared = []

    def spreadsheets(self):
        return self

    def values(self):
        return self

    class _Execute:
        def __init__(self, payload):
            self.payload = payload

        def execute(self):
            return self.payload

    @staticmethod
    def _title_of(range_value):
        return range_value.split("!")[0].strip("'")

    def get(self, **kwargs):
        if kwargs.get("fields") == "sheets.properties":
            return self._Execute(
                {
                    "sheets": [
                        {"properties": {"title": title, "sheetId": 100 + index}}
                        for index, title in enumerate(self.sheets)
                    ]
                }
            )
        title = self._title_of(kwargs["range"])
        rows = self.sheets.get(title, [])
        if kwargs["range"].endswith("A1:R1"):
            rows = rows[:1]
        return self._Execute({"values": [list(row) for row in rows]})

    def batchGet(self, **kwargs):
        return self._Execute(
            {
                "valueRanges": [
                    {"values": self.sheets.get(self._title_of(item), [[]])[:1]}
                    for item in kwargs["ranges"]
                ]
            }
        )

    def append(self, **kwargs):
        title = self._title_of(kwargs["range"])
        rows = self.sheets.setdefault(title, [])
        first = len(rows) + 1
        rows.extend(list(row) for row in kwargs["body"]["values"])
        return self._Execute({"updates": {"updatedRange": f"'{title}'!A{first}:R{len(rows)}"}})

    @staticmethod
    def _bounds(range_value):
        """(primeira linha, última linha ou None) da parte A2:R9 da faixa."""
        trecho = range_value.split("!", 1)[1]
        inicio, _, fim = trecho.partition(":")
        primeira = int(re.sub(r"[^0-9]", "", inicio) or 1)
        ultima = re.sub(r"[^0-9]", "", fim)
        return primeira, (int(ultima) if ultima else None)

    def clear(self, **kwargs):
        title = self._title_of(kwargs["range"])
        self.cleared.append(title)
        primeira, ultima = self._bounds(kwargs["range"])
        rows = self.sheets.setdefault(title, [])
        limite = len(rows) if ultima is None else min(ultima, len(rows))
        for indice in range(primeira - 1, limite):
            rows[indice] = [""] * 18
        # Faixa aberta (A2:R) zera tudo abaixo do cabeçalho.
        if ultima is None:
            self.sheets[title] = rows[:1]
        return self._Execute({})

    def update(self, **kwargs):
        title = self._title_of(kwargs["range"])
        primeira, _ultima = self._bounds(kwargs["range"])
        coluna = re.sub(r"[^A-Z]", "", kwargs["range"].split("!", 1)[1].split(":")[0])
        rows = self.sheets.setdefault(title, [])
        for deslocamento, valores in enumerate(kwargs["body"]["values"]):
            indice = primeira - 1 + deslocamento
            while len(rows) <= indice:
                rows.append([""] * 18)
            linha = (list(rows[indice]) + [""] * 18)[:18]
            if coluna == "A":
                linha = (list(valores) + [""] * 18)[:18]
            else:
                # Atualização de uma coluna só (ex.: o carimbo em P).
                posicao = ord(coluna) - ord("A")
                linha[posicao] = valores[0] if valores else ""
            rows[indice] = linha
        return self._Execute({})

    def batchUpdate(self, **kwargs):
        return self._Execute({})


def _pmo_request_row(tutor, carimbo, animais="Lunna"):
    row = [""] * 18
    row[0] = tutor
    row[1] = "Rua 20"
    row[2] = "1107"
    row[4] = "Jardim Benini"
    row[5] = "16999999999"
    row[7] = "1"
    row[8] = "0"
    row[9] = animais
    row[15] = carimbo
    row[16] = "PetOrlandia"
    return row


def _reconcile_fixture():
    oficial = _pmo_request_row("Tutor Antigo", "10/06/2026 11:03:20")
    perdida_1 = _pmo_request_row("Tutor Perdido 1", "22/08/2026 18:31:08", "Jujuba")
    perdida_2 = _pmo_request_row("Tutor Perdido 2", "01/09/2026 16:48:47", "Bela, Duds")
    return _FakeReconcileSheetsService(
        {
            "Vacinação 2026": [["Nome completo do tutor", "Endereço"]],
            "Solicitacoes de vacina": [PMO_REQUEST_HEADERS, oficial],
            "Solicitacoes": [PMO_REQUEST_HEADERS, perdida_1, perdida_2],
        }
    )


def test_reconcile_pmo_request_sheets_moves_lost_rows_and_repoints_visits(app, monkeypatch):
    """As solicitações que caíram na aba duplicada voltam para a aba oficial."""
    fake_service = _reconcile_fixture()
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.delenv("PMO_VACCINE_REQUEST_SHEET_TITLE", raising=False)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        for index, token in enumerate(("token-perdido-1", "token-perdido-2")):
            db.session.add(
                PmoVaccinationVisit(
                    spreadsheet_id="test-sheet-id",
                    sheet_gid="102",
                    sheet_title="Solicitacoes",
                    source_row=2 + index,
                    tutor_name=f"Tutor Perdido {index + 1}",
                    address="Rua 20, 1107, Jardim Benini",
                    phone1="16999999999",
                    dogs=1,
                    cats=0,
                    password=f"PMOA999{index}",
                    public_token=token,
                )
            )
        db.session.commit()

        result = reconcile_pmo_request_sheets()

        visit = PmoVaccinationVisit.query.filter_by(public_token="token-perdido-1").one()
        # Protocolo preservado: o morador continua abrindo o mesmo comprovante.
        assert visit.sheet_title == "Solicitacoes de vacina"
        assert visit.sheet_gid == "101"
        assert visit.source_row == 3

    assert result["canonical"] == "Solicitacoes de vacina"
    assert result["duplicates"] == ["Solicitacoes"]
    assert result["moved"] == 2
    assert result["repointed"] == 2
    assert result["unmatched"] == 0
    tutores = [row[0] for row in fake_service.sheets["Solicitacoes de vacina"][1:]]
    assert tutores == ["Tutor Antigo", "Tutor Perdido 1", "Tutor Perdido 2"]
    # A aba duplicada fica só com o cabeçalho: o sync não recria visitas repetidas.
    assert fake_service.sheets["Solicitacoes"] == [PMO_REQUEST_HEADERS]


def test_reconcile_pmo_request_sheets_keeps_duplicate_when_row_has_no_visit(app, monkeypatch):
    """Sem registro local para a linha, a aba duplicada não é limpa.

    Limpar ali faria o sync podar visitas que ainda apontam para aquela aba —
    e com elas o protocolo público já entregue ao morador. Acontece com linha
    digitada à mão e, principalmente, se a rotina rodar ligada a um banco que
    não é o de produção.
    """
    fake_service = _reconcile_fixture()
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.delenv("PMO_VACCINE_REQUEST_SHEET_TITLE", raising=False)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        result = reconcile_pmo_request_sheets()

    assert result["moved"] == 2
    assert result["repointed"] == 0
    assert result["unmatched"] == 2
    # As linhas chegaram na aba oficial, mas a duplicada continua intacta.
    assert len(fake_service.sheets["Solicitacoes de vacina"]) == 4
    assert len(fake_service.sheets["Solicitacoes"]) == 3
    # A duplicada em si continua intacta (a oficial pode ser reescrita pela fusão).
    assert "Solicitacoes" not in fake_service.cleared


def test_reconcile_pmo_request_sheets_is_idempotent(app, monkeypatch):
    fake_service = _reconcile_fixture()
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.delenv("PMO_VACCINE_REQUEST_SHEET_TITLE", raising=False)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        reconcile_pmo_request_sheets()
        # Recoloca as mesmas linhas na aba duplicada: rodar de novo não duplica.
        fake_service.sheets["Solicitacoes"] = [
            PMO_REQUEST_HEADERS,
            _pmo_request_row("Tutor Perdido 1", "22/08/2026 18:31:08", "Jujuba"),
        ]
        again = reconcile_pmo_request_sheets()

    assert again["moved"] == 0
    assert len(fake_service.sheets["Solicitacoes de vacina"]) == 4


def test_reconcile_pmo_request_sheets_dry_run_does_not_write(app, monkeypatch):
    fake_service = _reconcile_fixture()
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.delenv("PMO_VACCINE_REQUEST_SHEET_TITLE", raising=False)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        result = reconcile_pmo_request_sheets(apply=False)

    assert result["moved"] == 2
    assert len(fake_service.sheets["Solicitacoes de vacina"]) == 2
    assert fake_service.cleared == []


def test_pmo_public_link_renders_and_records_evaluation(app, client, monkeypatch):
    monkeypatch.setenv("PMO_VACCINE_EDUCATIONAL_VIDEO_URL", "https://youtu.be/abcDEF12345")
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lua", "species": "cao", "status": "vacinado"}],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 2,
    }

    with app.app_context():
        persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="sheet-test",
            sheet_gid="123",
            sheet_title="28/05/2026",
        )
        token = PmoVaccinationVisit.query.filter_by(sheet_gid="123").first().public_token

    response = client.get(f"/vacina-pmo/c/{token}")
    assert response.status_code == 200
    assert b"Carteirinha digital da vacina" in response.data
    assert b"Protocolo PMO-" in response.data
    assert b"(16) 99999-9999" in response.data
    # A senha da planilha (PMOA...) não é mais exposta na página pública;
    # o acesso do tutor passou a ser por telefone/primeiro acesso.
    assert b"Ver carteirinha" in response.data
    assert b"Comprovante simples para o tutor" in response.data
    assert b"Como usar esta carteirinha" in response.data
    assert b"Quando procurar ajuda" in response.data
    assert b"Video educativo" in response.data
    assert b"https://www.youtube.com/embed/abcDEF12345" in response.data

    post = client.post(
        f"/vacina-pmo/c/{token}",
        data={
            "rating": "5",
            "registration_rating": "4",
            "service_rating": "5",
            "information_rating": "5",
            "survey_rating": "4",
            "comment": "Atendimento excelente",
        },
    )
    assert post.status_code == 200

    with app.app_context():
        visit = get_vacina_pmo_public_visit(token)
        assert visit.evaluation_rating == 5
        assert visit.evaluation_registration_rating == 4
        assert visit.evaluation_service_rating == 5
        assert visit.evaluation_information_rating == 5
        assert visit.evaluation_survey_rating == 4
        assert visit.evaluation_comment == "Atendimento excelente"
        evaluated_state = get_saved_vacina_pmo_rows(sheet_gid="123")
        assert evaluated_state["rows"][0]["evaluationRegistrationRating"] == 4
        assert evaluated_state["rows"][0]["evaluationServiceRating"] == 5
        assert evaluated_state["rows"][0]["evaluationInformationRating"] == 5
        assert evaluated_state["rows"][0]["evaluationSurveyRating"] == 4
        assert evaluated_state["rows"][0]["evaluationComment"] == "Atendimento excelente"


def test_pmo_educational_videos_parse_short_series(monkeypatch):
    from services.vacina_pmo_service import get_pmo_educational_videos

    monkeypatch.setenv(
        "PMO_VACCINE_EDUCATIONAL_VIDEOS",
        "Parabéns | https://youtube.com/shorts/aaaAAA11111\n"
        "link quebrado | https://exemplo.com/video\n"
        "https://youtu.be/bbbBBB22222;"
        "Três | https://www.youtube.com/watch?v=cccCCC33333;"
        "Quatro | https://youtu.be/dddDDD44444;"
        "Cinco | https://youtu.be/eeeEEE55555",
    )
    videos = get_pmo_educational_videos()
    assert [v["embed_url"].rsplit("/", 1)[-1] for v in videos] == [
        "aaaAAA11111", "bbbBBB22222", "cccCCC33333", "dddDDD44444",
    ]
    assert videos[0]["title"] == "Parabéns"
    assert videos[1]["title"] == "Vídeo 2"

    monkeypatch.delenv("PMO_VACCINE_EDUCATIONAL_VIDEOS")
    assert get_pmo_educational_videos() == []


def test_pmo_public_link_shows_bat_guidance_and_short_videos(app, client, monkeypatch):
    monkeypatch.setenv("PMO_VACCINE_EDUCATIONAL_VIDEO_URL", "https://youtu.be/abcDEF12345")
    monkeypatch.setenv(
        "PMO_VACCINE_EDUCATIONAL_VIDEOS",
        "Viu um morcego? | https://youtube.com/shorts/morcEGO1234",
    )
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 2,
        "cats": 0,
        "animals": [
            {"name": "Lua", "species": "cao", "status": "vacinado"},
            {"name": "Thor", "species": "cao", "status": "vacinado"},
        ],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 2,
    }

    with app.app_context():
        persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="sheet-test",
            sheet_gid="123",
            sheet_title="28/05/2026",
        )
        visit = PmoVaccinationVisit.query.filter_by(sheet_gid="123").first()
        token = visit.public_token
        pmo_animal_id = visit.animals[0].id

    html = client.get(f"/vacina-pmo/c/{token}").get_data(as_text=True)
    assert "Parabéns pela vacinação" in html
    assert "Lua e Thor estão protegidos" in html
    assert "Morcegos e acidentes com pessoas" in html
    assert 'href="tel:+551638208207"' in html
    assert "(16) 3820-8207" in html
    assert 'href="https://wa.me/5516999712712"' in html
    assert "(16) 99971-2712" in html
    assert "vacina antirrábica humana" in html
    # A série curta substitui o vídeo longo.
    assert "https://www.youtube.com/embed/morcEGO1234" in html
    assert "1. Viu um morcego?" in html
    assert "https://www.youtube.com/embed/abcDEF12345" not in html
    # Números e fontes ficam recolhidos, sem poluir a tela.
    assert '<details class="more-info" id="saiba-mais">' in html
    assert "gov.br/saude/pt-br/assuntos/saude-de-a-a-z/r/raiva/raiva-humana" in html

    pet_html = client.get(f"/vacina-pmo/c/{token}/pet/{pmo_animal_id}").get_data(as_text=True)
    assert "Viu um morcego caído ou de dia?" in pet_html
    assert 'href="tel:+551638208207"' in pet_html
    assert 'href="https://wa.me/5516999712712"' in pet_html


def test_pmo_public_pet_card_is_tutor_friendly(app, client, monkeypatch):
    monkeypatch.setenv("PMO_VACCINE_EDUCATIONAL_VIDEO_URL", "https://www.youtube.com/watch?v=abcDEF12345")
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lua", "species": "cao", "status": "vacinado"}],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 2,
    }

    with app.app_context():
        persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="sheet-test",
            sheet_gid="123",
            sheet_title="28/05/2026",
        )
        visit = PmoVaccinationVisit.query.filter_by(sheet_gid="123").first()
        token = visit.public_token
        pmo_animal_id = visit.animals[0].id

    response = client.get(f"/vacina-pmo/c/{token}/pet/{pmo_animal_id}")
    assert response.status_code == 200
    assert b"Carteirinha de Lua" in response.data
    assert "Comprovante digital de vacinação antirrábica".encode() in response.data
    assert "Status da vacinação".encode() in response.data
    assert b"campanha" not in response.data.lower()
    assert b"Dose registrada. Guarde este comprovante" in response.data
    assert b"Orientacoes depois da vacina" in response.data
    assert b"mordida ou arranhao" in response.data
    assert b"Proximo reforco" in response.data
    assert b"Contagem para o reforco" in response.data
    assert b"Faltam" in response.data or b"reforco anual esta indicado" in response.data or b"reforco anual venceu" in response.data
    assert b"Nao e necessario vacinar Lua novamente antes de completar 1 ano da dose" in response.data
    assert b"Baixar certificado em PDF" in response.data
    assert b"Imprimir pagina" in response.data
    assert b"Video educativo" not in response.data
    assert b"https://www.youtube.com/embed/abcDEF12345" not in response.data
    assert b"Abrir ficha clinica" not in response.data

    # O momento mais quente da campanha: o tutor acabou de receber a
    # carteirinha do proprio pet. Antes nao havia convite nenhum aqui.
    body = response.get_data(as_text=True)
    assert "Quer ser avisado do reforço de Lua?" in body
    assert "Criar minha conta grátis" in body
    assert "Gratuito para tutores, sem cartão." in body
    assert "/primeiro-acesso" in body

    pdf_response = client.get(f"/vacina-pmo/c/{token}/pet/{pmo_animal_id}?format=pdf")
    assert pdf_response.status_code == 200
    assert pdf_response.mimetype == "application/pdf"
    assert pdf_response.headers["Content-Disposition"].startswith("attachment;")
    assert pdf_response.data.startswith(b"%PDF")


def test_login_respects_safe_next_url(app, client):
    with app.app_context():
        user = User(name="Tutor PMO", email="tutor-pmo@example.com", phone="+5516999999999")
        user.set_password("PMOA9999")
        db.session.add(user)
        db.session.commit()

    login_page = client.get("/login?next=/animal/3070/ficha")
    assert login_page.status_code == 200
    assert b'name="next" value="/animal/3070/ficha"' in login_page.data

    response = client.post(
        "/login",
        data={
            "login": "tutor-pmo@example.com",
            "password": "PMOA9999",
            "next": "/animal/3070/ficha",
        },
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/animal/3070/ficha")

    blocked = client.get("/login?next=https://example.org/phish")
    assert b'name="next" value="/"' in blocked.data


def test_login_redirects_pmo_pet_next_to_home(app, client):
    with app.app_context():
        user = User(name="Tutor PMO", email="tutor-pmo-next@example.com", phone="+5516999999998")
        user.set_password("PMOA9998")
        db.session.add(user)
        db.session.commit()

    pmo_pet_next = "/vacina-pmo/c/kUvJU6WDQXTq6ozj9GPf9UMi3cTfXSiSNmwknKXbjos/pet/1"
    login_page = client.get(f"/login?next={pmo_pet_next}")
    assert login_page.status_code == 200
    assert b'name="next" value="/"' in login_page.data
    assert pmo_pet_next.encode() not in login_page.data

    response = client.post(
        "/login",
        data={
            "login": "tutor-pmo-next@example.com",
            "password": "PMOA9998",
            "next": pmo_pet_next,
        },
    )
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/")


def test_pmo_request_history_shows_only_submitted_requests(app, client):
    with app.app_context():
        user = User(name="Tutor Historico", email="tutor-historico@example.com", phone="+5516999999997")
        user.set_password("PMOA9997")
        species = Species(name="Cachorro")
        db.session.add_all([user, species])
        db.session.flush()
        animal = Animal(name="Lunna", user_id=user.id, species=species, status="ativo")
        old_campaign = PmoVaccinationVisit(
            spreadsheet_id="campaign-sheet",
            sheet_gid="123",
            sheet_title="28/05/2026",
            source_row=2,
            tutor_name=user.name,
            address="Rua antiga",
            phone1=user.phone,
            dogs=1,
            cats=0,
            vaccine_date=date(2026, 5, 28),
            password="PMOA9997",
            public_token="old-campaign-token",
            tutor_user_id=user.id,
            note="Registro antigo de campanha",
        )
        request_visit = PmoVaccinationVisit(
            spreadsheet_id="request-sheet",
            sheet_gid="321",
            sheet_title="Solicitacoes",
            source_row=3,
            tutor_name=user.name,
            address="Rua 20, 1107, Cond.torino casa 73, Jardim Benini",
            phone1=user.phone,
            dogs=1,
            cats=0,
            vaccine_date=None,
            shift="Manha",
            password="PMOA9997",
            public_token="request-token",
            tutor_user_id=user.id,
            note="Solicitacao nova",
        )
        db.session.add_all([animal, old_campaign, request_visit])
        db.session.commit()

    client.post(
        "/login",
        data={
            "login": "tutor-historico@example.com",
            "password": "PMOA9997",
        },
    )
    response = client.get("/vacina-pmo/solicitar")

    assert response.status_code == 200
    assert b"Confira antes de enviar" in response.data
    assert b"Rua 20, 1107, Cond.torino casa 73, Jardim Benini" in response.data
    assert b"PMO-" in response.data
    assert b"Abrir comprovante" in response.data
    assert b"Solicita" in response.data
    assert b"normalmente nao precisa vacinar novamente agora" in response.data
    assert b"old-campaign-token" not in response.data
    assert b"Registro antigo de campanha" not in response.data


def test_pmo_request_form_splits_saved_legacy_profile_address(app, client):
    with app.app_context():
        user = User(
            name="Tutor Endereco",
            email="tutor-endereco@example.com",
            phone="+5516999999996",
            address="Rua 20, 1107, Cond.torino casa 73, Jardim Benini",
        )
        user.set_password("PMOA9996")
        species = Species(name="Cachorro")
        db.session.add_all([user, species])
        db.session.flush()
        db.session.add(Animal(name="Lunna", user_id=user.id, species=species, status="ativo"))
        db.session.commit()

    client.post(
        "/login",
        data={
            "login": "tutor-endereco@example.com",
            "password": "PMOA9996",
        },
    )

    response = client.get("/vacina-pmo/solicitar")

    assert response.status_code == 200
    assert b'name="address_street"' in response.data
    assert b'value="Rua 20"' in response.data
    assert b'value="1107"' in response.data
    assert b'value="Cond.torino casa 73"' in response.data
    assert b'value="Jardim Benini"' in response.data
    assert b'value="Rua 20, 1107, Cond.torino casa 73, Jardim Benini"' not in response.data


def test_pmo_request_form_shows_booster_countdown_before_submission(app, client):
    with app.app_context():
        user = User(name="Tutor Reforco", email="tutor-reforco@example.com", phone="+5516999999993")
        user.set_password("PMOA9993")
        species = Species(name="Cachorro")
        db.session.add_all([user, species])
        db.session.flush()
        animal = Animal(name="Lunna", user_id=user.id, species=species, status="ativo")
        db.session.add(animal)
        db.session.flush()
        db.session.add(
            Vacina(
                animal_id=animal.id,
                nome="Vacina Antirrabica",
                tipo="Obrigatoria",
                aplicada=True,
                aplicada_em=date.today() - timedelta(days=90),
                intervalo_dias=365,
                frequencia="Anual",
            )
        )
        db.session.commit()

    client.post(
        "/login",
        data={
            "login": "tutor-reforco@example.com",
            "password": "PMOA9993",
        },
    )

    response = client.get("/vacina-pmo/solicitar")

    assert response.status_code == 200
    assert b"Lunna ja recebeu vacina antirrabica ha menos de 1 ano" in response.data
    assert b"Normalmente nao e necessario vacinar novamente antes do reforco anual" in response.data
    assert b"Faltam" in response.data
    assert b"Reforco previsto" in response.data


def test_pmo_request_form_preserves_all_fields_after_validation_error(app, client):
    with app.app_context():
        user = User(name="Tutor Campos", email="tutor-campos@example.com", phone="")
        user.set_password("PMOA9995")
        species = Species(name="Cachorro")
        db.session.add_all([user, species])
        db.session.flush()
        animal = Animal(name="Lunna", user_id=user.id, species=species, status="ativo")
        db.session.add(animal)
        db.session.commit()
        animal_id = animal.id

    client.post(
        "/login",
        data={
            "login": "tutor-campos@example.com",
            "password": "PMOA9995",
        },
    )

    response = client.post(
        "/vacina-pmo/solicitar",
        data={
            "animal_ids": [str(animal_id)],
            "tutor": "Tutor Campos Atualizado",
            "email": "campos.novo@example.com",
            "cpf": "33333333334",
            "phone": "(16) 99999-1111",
            "phone2": "(16) 98888-2222",
            "address_street": "Rua 20, 1107, Cond.torino casa 73, Jardim Benini",
            "address_number": "",
            "address_complement": "",
            "address_neighborhood": "",
            "save_address": "1",
            "shift": "",
            "note": "Portao azul, chamar no interfone",
        },
    )

    assert response.status_code == 200
    assert b"turno preferencial" in response.data
    assert b'value="Tutor Campos Atualizado"' in response.data
    assert b'value="campos.novo@example.com"' in response.data
    assert b'value="33333333334"' in response.data
    assert b'value="(16) 99999-1111"' in response.data
    assert b'value="(16) 98888-2222"' in response.data
    assert b'value="Rua 20"' in response.data
    assert b'value="1107"' in response.data
    assert b'value="Cond.torino casa 73"' in response.data
    assert b'value="Jardim Benini"' in response.data
    assert b"Portao azul, chamar no interfone" in response.data
    assert b'name="save_address"' in response.data
    assert b"checked" in response.data


def test_pmo_request_success_syncs_profile_fields_and_structured_address(app, client, monkeypatch):
    class FakeExecute:
        def __init__(self, payload):
            self.payload = payload

        def execute(self):
            return self.payload

    class FakeSheetsService:
        def __init__(self):
            self.appended_body = None

        def spreadsheets(self):
            return self

        def values(self):
            return self

        def get(self, **kwargs):
            if kwargs.get("fields") == "sheets.properties":
                return FakeExecute({"sheets": [{"properties": {"title": "Solicitacoes", "sheetId": 321}}]})
            return FakeExecute({"values": [PMO_REQUEST_HEADERS]})

        def update(self, **kwargs):
            return FakeExecute({})

        def batchUpdate(self, **kwargs):
            return FakeExecute({})

        def append(self, **kwargs):
            self.appended_body = kwargs["body"]
            return FakeExecute({"updates": {"updatedRange": "'Solicitacoes'!A2:R2"}})

    fake_service = FakeSheetsService()
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        user = User(name="Tutor Antigo", email="tutor-sync@example.com", phone="")
        user.set_password("PMOA9994")
        species = Species(name="Cachorro")
        db.session.add_all([user, species])
        db.session.flush()
        animal = Animal(name="Lunna", user_id=user.id, species=species, status="ativo")
        db.session.add(animal)
        db.session.commit()
        user_id = user.id
        animal_id = animal.id

    client.post(
        "/login",
        data={
            "login": "tutor-sync@example.com",
            "password": "PMOA9994",
        },
    )
    response = client.post(
        "/vacina-pmo/solicitar",
        data={
            "animal_ids": [str(animal_id)],
            "tutor": "Tutor Novo",
            "email": "tutor-sync-novo@example.com",
            "cpf": "33333333335",
            "phone": "(16) 99999-3333",
            "phone2": "(16) 98888-4444",
            "address_street": "Rua 20",
            "address_number": "1107",
            "address_complement": "Cond.torino casa 73",
            "address_neighborhood": "Jardim Benini",
            "save_address": "1",
            "shift": "Manha",
            "note": "Portao azul",
        },
    )

    assert response.status_code == 302

    with app.app_context():
        user = db.session.get(User, user_id)
        visit = PmoVaccinationVisit.query.filter_by(tutor_user_id=user_id, sheet_title="Solicitacoes").one()

        assert user.name == "Tutor Novo"
        assert user.email == "tutor-sync-novo@example.com"
        assert user.cpf == "33333333335"
        assert user.phone == "(16) 99999-3333"
        assert user.address == "Rua 20, 1107, Cond.torino casa 73, Jardim Benini"
        assert user.endereco is not None
        assert user.endereco.rua == "Rua 20"
        assert user.endereco.numero == "1107"
        assert user.endereco.complemento == "Cond.torino casa 73"
        assert user.endereco.bairro == "Jardim Benini"
        assert visit.tutor_name == "Tutor Novo"
        assert visit.phone1 == "(16) 99999-3333"
        assert visit.phone2 == "(16) 98888-4444"
        assert visit.address == "Rua 20, 1107, Cond.torino casa 73, Jardim Benini"
        assert "CPF: 33333333335" in visit.note
        assert fake_service.appended_body["values"][0][1:5] == [
            "Rua 20",
            "1107",
            "Cond.torino casa 73",
            "Jardim Benini",
        ]


def test_pmo_visit_model_includes_evaluation_dimension_columns():
    columns = {column.name for column in PmoVaccinationVisit.__table__.columns}
    assert "evaluation_registration_rating" in columns
    assert "evaluation_service_rating" in columns
    assert "evaluation_information_rating" in columns
    assert "evaluation_survey_rating" in columns


def test_update_animal_status_writes_vaccinated_counts_to_source_sheet(app, monkeypatch):
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 2,
        "cats": 1,
        "animals": [
            {"name": "Lua", "species": "cao", "status": "pendente"},
            {"name": "Babi", "species": "cao", "status": "pendente"},
            {"name": "Mia", "species": "gato", "status": "pendente"},
        ],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 7,
    }

    fake_service = _FakeSheetsService()
    monkeypatch.setattr(
        vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service
    )
    monkeypatch.setattr(vacina_pmo_service, "_pmo_event_time_label", lambda: "09:15")

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        cao_id = next(a["id"] for a in saved[0]["animals"] if a["species"] == "cao")
        gato_id = next(a["id"] for a in saved[0]["animals"] if a["species"] == "gato")

        update_vacina_pmo_animal_status(cao_id, "vacinado")
        update_vacina_pmo_animal_status(gato_id, "vacinado")

    count_updates = [call for call in fake_service.updates if call["range"].endswith(f"{PMO_DOGS_VACCINATED_COLUMN}7:{PMO_CATS_VACCINATED_COLUMN}7")]
    note_updates = [call for call in fake_service.updates if call["range"].endswith(f"{PMO_NOTE_COLUMN}7")]
    assert len(count_updates) == 2
    assert len(note_updates) == 2
    last_count = count_updates[-1]
    assert last_count["spreadsheetId"] == "planilha-pmo"
    assert last_count["range"] == (
        f"'Vacinacao Antirrabica_7'!"
        f"{PMO_DOGS_VACCINATED_COLUMN}7:{PMO_CATS_VACCINATED_COLUMN}7"
    )
    assert last_count["body"] == {"values": [[1, 1]]}
    assert note_updates[-1]["body"] == {"values": [["09:15 - Lua: vacinado. | 09:15 - Mia: vacinado."]]}


def test_update_animal_status_skips_sheet_write_without_sheet_metadata(app, monkeypatch):
    visit = PmoVaccinationVisit(
        spreadsheet_id="",
        sheet_gid="",
        sheet_title="",
        source_row=0,
        tutor_name="Sem planilha",
        password="PMOX0000",
    )
    db.session.add(visit)
    db.session.flush()
    from models import PmoVaccinationAnimal

    animal = PmoVaccinationAnimal(
        visit=visit, position=1, name="Rex", species="cao", status="pendente"
    )
    db.session.add(animal)
    db.session.commit()

    called = {"count": 0}

    def fake_service():
        called["count"] += 1
        return _FakeSheetsService()

    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", fake_service)

    with app.app_context():
        update_vacina_pmo_animal_status(animal.id, "vacinado")

    assert called["count"] == 0


def test_update_animal_status_swallows_sheet_failures(app, monkeypatch):
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lua", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 5,
    }

    def broken_service():
        raise RuntimeError("sheets indisponivel")

    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", broken_service)

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        animal_id = saved[0]["animals"][0]["id"]
        result = update_vacina_pmo_animal_status(animal_id, "vacinado")

    assert result["animals"][0]["status"] == "vacinado"


def test_list_sheets_reuses_cache_until_invalidated(monkeypatch):
    calls = {"count": 0}

    class _FakeMetadataService:
        def spreadsheets(self):
            return self

        def get(self, *, spreadsheetId, fields):
            calls["count"] += 1
            return _FakeSheetsExecute(
                {"sheets": [{"properties": {"title": "13/08/2026", "sheetId": 873867760}}]}
            )

    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service", lambda: _FakeMetadataService())
    monkeypatch.setenv(
        "PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/planilha-cache/edit"
    )
    vacina_pmo_service.invalidate_vacina_pmo_sheets_cache()

    first = list_vacina_pmo_sheets()
    second = list_vacina_pmo_sheets()

    assert calls["count"] == 1  # a segunda leitura não vai ao Google
    assert second == first
    assert first[0]["gid"] == "873867760"

    first[0]["title"] = "mexido pelo chamador"
    assert list_vacina_pmo_sheets()[0]["title"] == "13/08/2026"  # cache imutável

    # Criar um dia novo precisa aparecer no seletor na hora.
    vacina_pmo_service.invalidate_vacina_pmo_sheets_cache()
    list_vacina_pmo_sheets()
    assert calls["count"] == 2

    assert list_vacina_pmo_sheets(use_cache=False)
    assert calls["count"] == 3
    vacina_pmo_service.invalidate_vacina_pmo_sheets_cache()


def _pmo_extra_animal_row(**overrides):
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor Extra",
        "address": "Rua 7, 310, Centro",
        "phone1": "5516988887777",
        "phone2": "",
        "dogs": 1,
        "cats": 1,
        "animals": [
            {"name": "Lua", "species": "cao", "status": "pendente"},
            {"name": "Mia", "species": "gato", "status": "pendente"},
        ],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA7777",
        "certificateUrl": "",
        "sourceRow": 7,
    }
    row.update(overrides)
    return row


def test_add_animal_writes_names_and_counts_and_keeps_dogs_first(app, monkeypatch):
    fake_service = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service)
    monkeypatch.setattr(vacina_pmo_service, "_pmo_event_time_label", lambda: "09:20")

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [_pmo_extra_animal_row()],
            spreadsheet_id="planilha-pmo",
            sheet_gid="770",
            sheet_title="Vacinacao Antirrabica_7",
        )
        updated = add_vacina_pmo_visit_animal(saved[0]["visitId"], "Bidu", "cao")

    # Cães primeiro, gatos depois: mesma ordem que o sync reconstrói da planilha.
    assert [animal["name"] for animal in updated["animals"]] == ["Lua", "Bidu", "Mia"]
    assert (updated["dogs"], updated["cats"]) == (2, 1)
    assert updated["animals"][1]["status"] == "pendente"

    name_updates = [
        call for call in fake_service.updates
        if call["range"].endswith(f"{PMO_ANIMAL_NAMES_COLUMN}7")
    ]
    count_updates = [
        call for call in fake_service.updates
        if call["range"].endswith(f"{PMO_DOGS_COLUMN}7:{PMO_CATS_COLUMN}7")
    ]
    note_updates = [
        call for call in fake_service.updates if call["range"].endswith(f"{PMO_NOTE_COLUMN}7")
    ]
    assert name_updates[-1]["body"] == {"values": [["Lua, Bidu, Mia"]]}
    assert count_updates[-1]["body"] == {"values": [[2, 1]]}
    assert note_updates[-1]["body"] == {"values": [["09:20 - Bidu (cão) incluído na hora."]]}


def test_added_animal_survives_next_sheet_sync(app, monkeypatch):
    fake_service = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service)

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [_pmo_extra_animal_row()],
            spreadsheet_id="planilha-pmo",
            sheet_gid="771",
            sheet_title="Vacinacao Antirrabica_7",
        )
        updated = add_vacina_pmo_visit_animal(saved[0]["visitId"], "Bidu", "cao")
        added_id = next(a["id"] for a in updated["animals"] if a["name"] == "Bidu")
        update_vacina_pmo_animal_status(added_id, "vacinado")

        # Reconstrói a linha da planilha com o que o app acabou de gravar (H, I e J)
        # e re-sincroniza: é assim que o animal incluído na hora se mantém.
        names = next(
            call for call in reversed(fake_service.updates)
            if call["range"].endswith(f"{PMO_ANIMAL_NAMES_COLUMN}7")
        )["body"]["values"][0][0]
        dogs, cats = next(
            call for call in reversed(fake_service.updates)
            if call["range"].endswith(f"{PMO_DOGS_COLUMN}7:{PMO_CATS_COLUMN}7")
        )["body"]["values"][0]

        sheet_row = [
            "Tutor Extra", "Rua 7", "310", "", "Centro",
            "5516988887777", "", dogs, cats, names, "", "28/05/2026",
            "", "", "", "", "", "Manha",
        ]
        parsed = parse_vacina_pmo_rows([[] for _ in range(6)] + [sheet_row])
        persist_vacina_pmo_rows(
            parsed,
            spreadsheet_id="planilha-pmo",
            sheet_gid="771",
            sheet_title="Vacinacao Antirrabica_7",
        )
        state = get_saved_vacina_pmo_rows(sheet_gid="771")

    animals = state["rows"][0]["animals"]
    assert [(a["name"], a["species"]) for a in animals] == [
        ("Lua", "cao"), ("Bidu", "cao"), ("Mia", "gato")
    ]
    assert [a["status"] for a in animals] == ["pendente", "vacinado", "pendente"]


def test_add_animal_rejects_duplicate_species_and_overflow(app, monkeypatch):
    fake_service = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service)

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [_pmo_extra_animal_row()],
            spreadsheet_id="planilha-pmo",
            sheet_gid="772",
            sheet_title="Vacinacao Antirrabica_7",
        )
        visit_id = saved[0]["visitId"]

        with pytest.raises(ValueError):
            add_vacina_pmo_visit_animal(visit_id, "lua", "cao")  # já existe (sem acento/caixa)
        with pytest.raises(ValueError):
            add_vacina_pmo_visit_animal(visit_id, "Bidu", "coelho")
        with pytest.raises(ValueError):
            add_vacina_pmo_visit_animal(visit_id, "Bidu, Rex", "cao")  # vira dois no sync
        with pytest.raises(ValueError):
            add_vacina_pmo_visit_animal(visit_id, "", "cao")

        for index in range(PMO_VISIT_ANIMALS_MAX - 2):
            add_vacina_pmo_visit_animal(visit_id, f"Extra{index}", "cao")
        with pytest.raises(ValueError):
            add_vacina_pmo_visit_animal(visit_id, "UmAMais", "cao")

        state = get_saved_vacina_pmo_rows(sheet_gid="772")

    assert len(state["rows"][0]["animals"]) == PMO_VISIT_ANIMALS_MAX


def test_pmo_add_animal_endpoint_requires_vaccinator_role(app, client, monkeypatch):
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: _FakeSheetsService())

    with app.app_context():
        admin = User(name="Admin Extra", email="admin-extra-animal@example.com", role="admin")
        admin.set_password("senha")
        tutor = User(name="Tutor Comum", email="tutor-extra-animal@example.com", role="adotante")
        tutor.set_password("senha")
        db.session.add_all([admin, tutor])
        persist_vacina_pmo_rows(
            [_pmo_extra_animal_row(sourceRow=3)],
            spreadsheet_id="planilha-pmo",
            sheet_gid="773",
            sheet_title="28/05/2026",
        )
        db.session.commit()
        visit_id = PmoVaccinationVisit.query.filter_by(sheet_gid="773").one().id

    # Login de verdade nos dois clientes: _pmo_login (session_transaction) não
    # isola sessões quando o mesmo teste usa duas identidades.
    tutor_client = app.test_client()
    tutor_client.post(
        "/login", data={"email": "tutor-extra-animal@example.com", "password": "senha"}
    )
    blocked = tutor_client.post(
        f"/vacina-pmo/visit/{visit_id}/animal", json={"name": "Bidu", "species": "cao"}
    )
    # handle_http_exception mascara 403 como 404 nas respostas JSON.
    assert blocked.status_code == 404

    client.post("/login", data={"email": "admin-extra-animal@example.com", "password": "senha"})
    created = client.post(f"/vacina-pmo/visit/{visit_id}/animal", json={"name": "Bidu", "species": "cao"})
    invalid = client.post(f"/vacina-pmo/visit/{visit_id}/animal", json={"name": "Bidu", "species": ""})

    assert created.status_code == 200
    assert [a["name"] for a in created.get_json()["row"]["animals"]] == ["Lua", "Bidu", "Mia"]
    assert invalid.status_code == 400
    assert invalid.get_json()["success"] is False


def test_append_visit_note_preserves_existing_observation_in_same_cell(app, monkeypatch):
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lua", "species": "cao", "status": "pendente"}],
        "note": "Portão azul",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 6,
    }

    fake_service = _FakeSheetsService()
    monkeypatch.setattr(
        vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service
    )
    monkeypatch.setattr(vacina_pmo_service, "_pmo_event_time_label", lambda: "10:40")

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        result = append_vacina_pmo_visit_note(saved[0]["visitId"], " ligar no horário do almoço ")

    assert result["note"] == "Portão azul | 10:40 - ligar no horário do almoço"
    assert fake_service.updates[-1]["range"] == f"'Vacinacao Antirrabica_7'!{PMO_NOTE_COLUMN}6"
    assert fake_service.updates[-1]["body"] == {
        "values": [["Portão azul | 10:40 - ligar no horário do almoço"]]
    }


def test_update_attended_by_writes_name_to_column_o(app, monkeypatch):
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lua", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 9,
    }

    fake_service = _FakeSheetsService()
    monkeypatch.setattr(
        vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service
    )

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        visit_id = saved[0]["visitId"]
        result = update_vacina_pmo_visit_attended_by(visit_id, "  João Maria  ")

    assert result["attendedBy"] == "João Maria"
    assert len(fake_service.updates) == 1
    update = fake_service.updates[0]
    assert update["spreadsheetId"] == "planilha-pmo"
    assert update["range"] == (
        f"'Vacinacao Antirrabica_7'!{PMO_ATTENDED_BY_COLUMN}9"
    )
    assert update["body"] == {"values": [["João Maria"]]}


def test_update_attended_by_clears_value_when_empty(app, monkeypatch):
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lua", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 4,
        "attendedBy": "Vizinho Pedro",
    }

    fake_service = _FakeSheetsService()
    monkeypatch.setattr(
        vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service
    )

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        assert saved[0]["attendedBy"] == "Vizinho Pedro"
        visit_id = saved[0]["visitId"]
        result = update_vacina_pmo_visit_attended_by(visit_id, "")

    assert result["attendedBy"] == ""
    visit = PmoVaccinationVisit.query.get(visit_id)
    assert visit.attended_by is None
    assert fake_service.updates[-1]["body"] == {"values": [[""]]}


def test_status_update_defaults_attended_by_to_tutor_in_column_o(app, monkeypatch):
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Ivone Aparecida Verdun",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lua", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 5,
    }

    fake_service = _FakeSheetsService()
    monkeypatch.setattr(
        vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service
    )

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        animal_id = saved[0]["animals"][0]["id"]
        result = update_vacina_pmo_animal_status(animal_id, "vacinado")

    # O painel continua mostrando "tutor atendeu" (sem chip de outra pessoa)...
    assert result["attendedBy"] == ""
    attended_updates = [
        call
        for call in fake_service.updates
        if call["range"].endswith(f"{PMO_ATTENDED_BY_COLUMN}5")
    ]
    # ...mas a coluna O da planilha recebe o nome do cadastro automaticamente.
    assert attended_updates[-1]["body"] == {"values": [["Ivone Aparecida Verdun"]]}


def test_status_update_keeps_column_o_blank_when_nobody_attended(app, monkeypatch):
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor Ausente",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Rex", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 6,
    }

    fake_service = _FakeSheetsService()
    monkeypatch.setattr(
        vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service
    )

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        animal_id = saved[0]["animals"][0]["id"]
        update_vacina_pmo_animal_status(animal_id, "ausente")

    attended_updates = [
        call
        for call in fake_service.updates
        if call["range"].endswith(f"{PMO_ATTENDED_BY_COLUMN}6")
    ]
    assert attended_updates[-1]["body"] == {"values": [[""]]}


def test_typed_attended_by_takes_precedence_over_tutor_fallback(app, monkeypatch):
    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lua", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 8,
    }

    fake_service = _FakeSheetsService()
    monkeypatch.setattr(
        vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service
    )

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        visit_id = saved[0]["visitId"]
        animal_id = saved[0]["animals"][0]["id"]
        update_vacina_pmo_visit_attended_by(visit_id, "Vizinho Pedro")
        update_vacina_pmo_animal_status(animal_id, "vacinado")
        # Limpar o nome com a visita já vacinada volta para o tutor do cadastro.
        update_vacina_pmo_visit_attended_by(visit_id, "")

    attended_updates = [
        call
        for call in fake_service.updates
        if call["range"].endswith(f"{PMO_ATTENDED_BY_COLUMN}8")
    ]
    assert attended_updates[0]["body"] == {"values": [["Vizinho Pedro"]]}
    assert attended_updates[1]["body"] == {"values": [["Vizinho Pedro"]]}
    assert attended_updates[-1]["body"] == {"values": [["Tutor PMO"]]}


def _color_request(body):
    return body["requests"][0]["repeatCell"]


def _color_dict(body):
    return _color_request(body)["cell"]["userEnteredFormat"]["backgroundColor"]


def test_status_color_all_vaccinated_paints_green(app, monkeypatch):
    from services.vacina_pmo_service import PMO_STATUS_COLORS

    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 2,
        "cats": 0,
        "animals": [
            {"name": "Lua", "species": "cao", "status": "pendente"},
            {"name": "Babi", "species": "cao", "status": "pendente"},
        ],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 5,
    }

    fake = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao_5",
        )
        ids = [a["id"] for a in saved[0]["animals"]]
        update_vacina_pmo_animal_status(ids[0], "vacinado")
        update_vacina_pmo_animal_status(ids[1], "vacinado")

    assert len(fake.batch_updates) == 2
    last = fake.batch_updates[-1]
    assert last["spreadsheetId"] == "planilha-pmo"
    range_ = _color_request(last["body"])["range"]
    assert range_["sheetId"] == 123
    assert range_["startRowIndex"] == 4 and range_["endRowIndex"] == 5
    assert range_["startColumnIndex"] == 0 and range_["endColumnIndex"] == 1
    assert _color_dict(last["body"]) == PMO_STATUS_COLORS["vacinado"]


def test_status_color_partial_paints_yellow(app, monkeypatch):
    from services.vacina_pmo_service import PMO_STATUS_COLORS

    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 2,
        "cats": 0,
        "animals": [
            {"name": "Lua", "species": "cao", "status": "pendente"},
            {"name": "Babi", "species": "cao", "status": "pendente"},
        ],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 6,
    }

    fake = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="321",
            sheet_title="Vacinacao_6",
        )
        first_id = saved[0]["animals"][0]["id"]
        update_vacina_pmo_animal_status(first_id, "vacinado")

    last = fake.batch_updates[-1]
    assert _color_dict(last["body"]) == PMO_STATUS_COLORS["parcial"]


def test_status_color_recusou_overrides_vaccinated_with_red(app, monkeypatch):
    from services.vacina_pmo_service import PMO_STATUS_COLORS

    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 2,
        "cats": 0,
        "animals": [
            {"name": "Lua", "species": "cao", "status": "pendente"},
            {"name": "Babi", "species": "cao", "status": "pendente"},
        ],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 8,
    }

    fake = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="555",
            sheet_title="Vacinacao_8",
        )
        ids = [a["id"] for a in saved[0]["animals"]]
        update_vacina_pmo_animal_status(ids[0], "vacinado")
        update_vacina_pmo_animal_status(ids[1], "recusou")

    last = fake.batch_updates[-1]
    assert _color_dict(last["body"]) == PMO_STATUS_COLORS["recusou"]


def test_status_color_ausente_paints_orange(app, monkeypatch):
    from services.vacina_pmo_service import PMO_STATUS_COLORS

    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lua", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 11,
    }

    fake = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="777",
            sheet_title="Vacinacao_11",
        )
        update_vacina_pmo_animal_status(saved[0]["animals"][0]["id"], "ausente")

    last = fake.batch_updates[-1]
    assert _color_dict(last["body"]) == PMO_STATUS_COLORS["ausente"]


def test_status_color_back_to_pendente_clears_to_white(app, monkeypatch):
    from services.vacina_pmo_service import PMO_STATUS_CLEAR_COLOR

    row = {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lua", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": 12,
    }

    fake = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [row],
            spreadsheet_id="planilha-pmo",
            sheet_gid="999",
            sheet_title="Vacinacao_12",
        )
        animal_id = saved[0]["animals"][0]["id"]
        update_vacina_pmo_animal_status(animal_id, "vacinado")
        update_vacina_pmo_animal_status(animal_id, "pendente")

    assert _color_dict(fake.batch_updates[-1]["body"]) == PMO_STATUS_CLEAR_COLOR


# ——— Criar dia de vacinação ————————————————————————————————————————————————

def test_distribute_pmo_houses_respects_shift_targets():
    # 15 casas com 2 animais cada. O nº de animais manda: manhã enche até ~13
    # (6 casas = 12 animais), tarde leva o resto até o teto de 24 (mais 6 casas).
    houses = [{"sourceRow": i, "dogs": 1, "cats": 1} for i in range(1, 16)]

    plan = vacina_pmo_service.distribute_pmo_houses(houses)

    assert plan["manha_animals"] == 12
    assert plan["tarde_animals"] == 12
    assert plan["manha_animals"] + plan["tarde_animals"] <= 24
    assert [h["sourceRow"] for h in plan["Manha"]] == [1, 2, 3, 4, 5, 6]
    assert [h["sourceRow"] for h in plan["Tarde"]] == [7, 8, 9, 10, 11, 12]


def test_distribute_pmo_houses_never_exceeds_daily_animal_cap():
    # Famílias grandes (4 animais) não podem mais estourar: antes a regressão de
    # "mínimo de casas" forçava 5 casas à tarde e o dia ia a 29.
    houses = [{"sourceRow": i, "dogs": 4, "cats": 0} for i in range(1, 20)]

    plan = vacina_pmo_service.distribute_pmo_houses(houses)

    assert plan["manha_animals"] + plan["tarde_animals"] <= 24


def test_distribute_pmo_houses_never_exceeds_template_rows():
    houses = [{"sourceRow": i, "dogs": 1, "cats": 0} for i in range(1, 40)]

    plan = vacina_pmo_service.distribute_pmo_houses(houses)

    assert len(plan["Manha"]) <= 9
    assert len(plan["Tarde"]) <= 9


def test_empty_shift_slots_skips_header_and_summary_rows():
    def _row(turno, first=""):
        row = [""] * 18
        row[0] = first
        row[17] = turno
        return row

    values = [
        _row("Turno"),            # linha 1: cabeçalho
        _row("Manhã"),            # linha 2: vaga manhã
        _row("Manhã"),            # linha 3: vaga manhã
        _row("Manhã", "Resumo"),  # linha 4: A preenchido -> ignora
        _row("Tarde"),            # linha 5: vaga tarde
    ]

    assert vacina_pmo_service._pmo_empty_shift_slots(values, "Manha") == [2, 3]
    assert vacina_pmo_service._pmo_empty_shift_slots(values, "Tarde") == [5]


def test_scheduled_rows_from_backgrounds_detects_painted_rows():
    backgrounds = [
        None,                                           # linha 1: sem cor
        {"red": 1.0, "green": 1.0, "blue": 1.0},        # linha 2: branca
        {"red": 0.851, "green": 0.918, "blue": 0.827},  # linha 3: verde -> agendada
    ]

    assert vacina_pmo_service._pmo_scheduled_rows_from_backgrounds(backgrounds) == {3}


def test_pmo_color_is_white():
    assert vacina_pmo_service._pmo_color_is_white(None) is True
    assert vacina_pmo_service._pmo_color_is_white({"red": 0.95, "green": 0.95, "blue": 0.95}) is True
    assert vacina_pmo_service._pmo_color_is_white({"red": 0.851, "green": 0.918, "blue": 0.827}) is False


class _FakeMetaService:
    def __init__(self, titles):
        self.titles = titles

    def spreadsheets(self):
        return self

    def get(self, *, spreadsheetId, fields):
        self._payload = {"sheets": [{"properties": {"title": t}} for t in self.titles]}
        return self

    def execute(self):
        return self._payload


def test_resolve_pmo_sheet_title_is_tolerant_to_case_accent_spaces():
    svc = _FakeMetaService(["Inscrições  a Agendar ", "padrão", "Agendadas"])

    assert (
        vacina_pmo_service._resolve_pmo_sheet_title(svc, "X", "inscrições a agendar")
        == "Inscrições  a Agendar "
    )
    assert vacina_pmo_service._resolve_pmo_sheet_title(svc, "X", "PADRAO") == "padrão"


def test_resolve_pmo_sheet_title_lists_available_tabs_on_failure():
    import pytest

    svc = _FakeMetaService(["Respostas ao formulário", "Agendadas"])
    with pytest.raises(ValueError) as exc:
        vacina_pmo_service._resolve_pmo_sheet_title(svc, "X", "inscrições a agendar")

    message = str(exc.value)
    assert "Respostas ao formulário" in message
    assert "Agendadas" in message


def _pmo_house(source_row, *, endereco="", complemento="", dogs=1, cats=0):
    cells = [""] * 11
    cells[1] = endereco      # B
    cells[3] = complemento   # D
    return {"sourceRow": source_row, "dogs": dogs, "cats": cats, "cells": cells}


def test_pmo_is_condo_detects_keyword_in_complement():
    assert vacina_pmo_service._pmo_is_condo(_pmo_house(1, complemento="Condomínio Torino"))
    assert vacina_pmo_service._pmo_is_condo(_pmo_house(2, complemento="A - Condominio Quebec Casa 182"))
    assert not vacina_pmo_service._pmo_is_condo(_pmo_house(3, complemento="Casa"))
    assert not vacina_pmo_service._pmo_is_condo(_pmo_house(4, complemento=""))


def test_plan_pmo_day_groups_first_condo_in_morning_and_skips_others():
    houses = [
        _pmo_house(1, endereco="Rua 20 - 1107", complemento="Condomínio Torino"),
        _pmo_house(2, endereco="Rua 20 - 1107", complemento="Condomínio Torino"),
        _pmo_house(3, endereco="Rua 20 - 1107", complemento="Condomínio Torino"),
        _pmo_house(4, endereco="Rua 20 955A", complemento="Condomínio Quebec"),
        _pmo_house(5, endereco="Rua 20 955A", complemento="Condomínio Quebec"),
        _pmo_house(6, complemento="Casa"),
        _pmo_house(7),
        _pmo_house(8),
        _pmo_house(9),
        _pmo_house(10),
        _pmo_house(11),
        _pmo_house(12),
    ]

    plan = vacina_pmo_service.plan_pmo_day(houses)

    assert plan["condo"] == "Torino"
    manha_src = [h["sourceRow"] for h in plan["Manha"]]
    tarde_src = [h["sourceRow"] for h in plan["Tarde"]]
    # As 3 unidades do Torino abrem a manhã, juntas.
    assert manha_src[:3] == [1, 2, 3]
    # O outro condomínio (Quebec, linhas 4 e 5) fica de fora do dia.
    assert 4 not in manha_src + tarde_src
    assert 5 not in manha_src + tarde_src


def test_plan_pmo_day_groups_condo_units_despite_messy_complement():
    houses = [
        _pmo_house(1, endereco="Rua 20 955A ", complemento="Condomínio Quebec. Casa 87"),
        _pmo_house(2, endereco="Rua 20 955A", complemento="A - Condominio Quebec Casa 182"),
        _pmo_house(3, endereco="rua 20 955a", complemento="Condomínio Quebec  - Casa 85"),
        _pmo_house(4, complemento="Casa"),
    ]

    plan = vacina_pmo_service.plan_pmo_day(houses)

    assert plan["condo"] == "Quebec"
    condo_units = [h for h in plan["Manha"] if vacina_pmo_service._pmo_is_condo(h)]
    assert sorted(h["sourceRow"] for h in condo_units) == [1, 2, 3]


def test_build_animals_truncates_overlong_name_to_db_limit():
    # Regressão: cadastro com muitos nomes em texto livre (todos entre parênteses)
    # virava um único nome gigante e estourava o varchar(120), derrubando o sync.
    long_name = "(" + ", ".join(f"Bicho{i}" for i in range(40)) + ") gatos e cães"
    assert len(long_name) > 120

    animals = vacina_pmo_service._build_animals([long_name], 0, 1)

    assert len(animals) == 1
    assert len(animals[0]["name"]) <= vacina_pmo_service.PMO_ANIMAL_NAME_MAX


def _animal_name_row(source_row=6):
    return {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 2,
        "animals": [
            {"name": "Cao 1", "species": "cao", "status": "pendente"},
            {"name": "Gato 1", "species": "gato", "status": "pendente"},
            {"name": "Gato 2", "species": "gato", "status": "pendente"},
        ],
        "note": "",
        "date": "2026-06-10",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": source_row,
    }


def test_update_animal_name_writes_all_names_to_column_j(app, monkeypatch):
    from services.vacina_pmo_service import (
        PMO_ANIMAL_NAMES_COLUMN,
        update_vacina_pmo_animal_name,
    )

    fake = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [_animal_name_row()],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        result = update_vacina_pmo_animal_name(saved[0]["animals"][1]["id"], "  Mimi ")

    assert [a["name"] for a in result["animals"]] == ["Cao 1", "Mimi", "Gato 2"]
    update = fake.updates[-1]
    assert update["range"] == f"'Vacinacao Antirrabica_7'!{PMO_ANIMAL_NAMES_COLUMN}6"
    assert update["body"] == {"values": [["Cao 1, Mimi, Gato 2"]]}


def test_update_animal_name_rejects_empty_and_separators(app, monkeypatch):
    import pytest

    from services.vacina_pmo_service import update_vacina_pmo_animal_name

    fake = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [_animal_name_row()],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        animal_id = saved[0]["animals"][0]["id"]
        with pytest.raises(ValueError):
            update_vacina_pmo_animal_name(animal_id, "   ")
        with pytest.raises(ValueError):
            update_vacina_pmo_animal_name(animal_id, "Rex, Toto")


def test_update_animal_name_renames_auto_created_real_animal(app, monkeypatch):
    from services.vacina_pmo_service import (
        update_vacina_pmo_animal_name,
        update_vacina_pmo_animal_status,
    )

    fake = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [_animal_name_row()],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        animal_id = saved[0]["animals"][0]["id"]
        # vacinar cria o cadastro real ("Cao 1"); o rename deve acompanhar
        result = update_vacina_pmo_animal_status(animal_id, "vacinado")
        real_id = result["animals"][0]["animalId"]
        update_vacina_pmo_animal_name(animal_id, "Thor")
        real = db.session.get(Animal, real_id)
        assert real.name == "Thor"


def test_pmo_is_master_sheet_matches_ignoring_accent_and_case():
    assert vacina_pmo_service._pmo_is_master_sheet("Vacinação 2026")
    assert vacina_pmo_service._pmo_is_master_sheet("vacinacao 2026")
    assert vacina_pmo_service._pmo_is_master_sheet("  Vacinação  2026 ")
    assert not vacina_pmo_service._pmo_is_master_sheet("03/06/2026")
    assert not vacina_pmo_service._pmo_is_master_sheet("Inscrição a agendar")
    assert not vacina_pmo_service._pmo_is_master_sheet("")


# ——— Perdas por visita ———————————————————————————————————————————————————————


def _losses_row(source_row=5):
    return {
        "id": "sheet-1",
        "status": "pendente",
        "tutor": "Tutor PMO",
        "address": "Rua 1, 10, Centro",
        "phone1": "5516999999999",
        "phone2": "",
        "dogs": 1,
        "cats": 0,
        "animals": [{"name": "Lua", "species": "cao", "status": "pendente"}],
        "note": "",
        "date": "2026-05-28",
        "shift": "Manha",
        "password": "PMOA9999",
        "certificateUrl": "",
        "sourceRow": source_row,
    }


def test_update_visit_losses_saves_value_and_notes_sheet(app, monkeypatch):
    from services.vacina_pmo_service import update_vacina_pmo_visit_losses

    fake_service = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service)
    monkeypatch.setattr(vacina_pmo_service, "_pmo_event_time_label", lambda: "10:55")

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [_losses_row()],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        visit_id = saved[0]["visitId"]
        result = update_vacina_pmo_visit_losses(visit_id, 1)

    assert result["losses"] == 1
    visit = db.session.get(PmoVaccinationVisit, visit_id)
    assert visit.losses == 1
    assert "10:55 - 1 dose perdida nesta casa." in (visit.note or "")
    note_updates = [
        call for call in fake_service.updates if call["range"].endswith(f"{PMO_NOTE_COLUMN}5")
    ]
    assert "1 dose perdida" in note_updates[-1]["body"]["values"][0][0]


def test_update_visit_losses_rejects_invalid_values(app, monkeypatch):
    import pytest

    from services.vacina_pmo_service import update_vacina_pmo_visit_losses

    fake_service = _FakeSheetsService()
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake_service)

    with app.app_context():
        saved = persist_vacina_pmo_rows(
            [_losses_row()],
            spreadsheet_id="planilha-pmo",
            sheet_gid="123",
            sheet_title="Vacinacao Antirrabica_7",
        )
        visit_id = saved[0]["visitId"]
        with pytest.raises(ValueError):
            update_vacina_pmo_visit_losses(visit_id, -1)
        with pytest.raises(ValueError):
            update_vacina_pmo_visit_losses(visit_id, "abc")
        with pytest.raises(ValueError):
            update_vacina_pmo_visit_losses(visit_id, 31)


# ——— Compilação do Controle de doses —————————————————————————————————————————


class _FakeExec:
    def __init__(self, payload):
        self._payload = payload

    def execute(self):
        return self._payload


class _FakeDosesValues:
    def __init__(self, svc):
        self._svc = svc

    def get(self, *, spreadsheetId, range):
        title = range.split("!")[0].strip("'")
        values = self._svc.values_by_title.get(title, [])
        return _FakeExec({"values": [list(row) for row in values]})

    def batchUpdate(self, *, spreadsheetId, body):
        self._svc.value_updates.append(body)
        return _FakeExec({})


class _FakeDosesSheetsService:
    """Fake da API Sheets para o compilador (metadados + leitura + escritas)."""

    def __init__(self, metadata, values_by_title):
        self.metadata = metadata
        self.values_by_title = values_by_title
        self.value_updates = []
        self.batch_requests = []

    def spreadsheets(self):
        return self

    def values(self):
        return _FakeDosesValues(self)

    def get(self, *, spreadsheetId, fields=None, **kwargs):
        return _FakeExec(self.metadata)

    def batchUpdate(self, *, spreadsheetId, body):
        self.batch_requests.append(body)
        return _FakeExec({})


def _day_tab_row(tutor, dogs_vac, cats_vac, shift):
    row = [""] * 18
    row[0] = tutor
    row[12] = str(dogs_vac)
    row[13] = str(cats_vac)
    row[17] = shift
    return row


def _doses_tab_values():
    return [
        ["Junho"],
        [],
        ["Estoque:", "150"],
        ["Recebida no mês:", ""],
        ["", "03/06/2026"],
        ["Doses utilizadas:", "25", "", "", "", "", "", "", "", "50"],
        ["Cachorros:", "19"],
        ["Gatos:", "4"],
        ["Perdas:", "2"],
        [],
        ["Estoque ao final do mês:"],
    ]


def _compile_metadata():
    return {
        "sheets": [
            {"properties": {"sheetId": 999, "title": "Controle de doses"}},
            {"properties": {"sheetId": 555, "title": "08/06/2026"}},
            {
                "properties": {
                    "sheetId": 333,
                    "title": "03/06/2026",
                    "tabColor": {"green": 1.0},
                }
            },
            {"properties": {"sheetId": 444, "title": "17/06/2026"}},
        ]
    }


def _seed_compile_visits(spreadsheet_id, *, losses_manha=1):
    from models import PmoVaccinationAnimal

    visit_manha = PmoVaccinationVisit(
        spreadsheet_id=spreadsheet_id,
        sheet_gid="555",
        sheet_title="08/06/2026",
        source_row=2,
        tutor_name="Maria",
        password="PMOA0001",
        shift="Manha",
        losses=losses_manha,
    )
    visit_tarde = PmoVaccinationVisit(
        spreadsheet_id=spreadsheet_id,
        sheet_gid="555",
        sheet_title="08/06/2026",
        source_row=16,
        tutor_name="José",
        password="PMOA0002",
        shift="Tarde",
        losses=0,
    )
    db.session.add_all([visit_manha, visit_tarde])
    db.session.flush()
    db.session.add_all(
        [
            PmoVaccinationAnimal(visit=visit_manha, position=1, name="Rex", species="cao", status="vacinado"),
            PmoVaccinationAnimal(visit=visit_manha, position=2, name="Bolt", species="cao", status="vacinado"),
            PmoVaccinationAnimal(visit=visit_tarde, position=1, name="Mia", species="gato", status="vacinado"),
        ]
    )
    db.session.commit()


def _patch_compile_clock(monkeypatch):
    from datetime import datetime

    monkeypatch.setattr(
        vacina_pmo_service, "now_in_brazil", lambda: datetime(2026, 6, 10, 19, 30)
    )


def test_compile_controle_de_doses_writes_columns_and_paints_tab(app, monkeypatch):
    from services.sfa_service import _extract_google_sheet_id
    from services.vacina_pmo_service import DEFAULT_SHEET_URL, compile_controle_de_doses

    spreadsheet_id = _extract_google_sheet_id(DEFAULT_SHEET_URL)
    day_values = [
        ["Nome completo do tutor"] + [""] * 17,
        _day_tab_row("Maria", 2, 0, "Manhã"),
        _day_tab_row("José", 0, 1, "Tarde"),
    ]
    fake = _FakeDosesSheetsService(
        _compile_metadata(),
        {"Controle de doses": _doses_tab_values(), "08/06/2026": day_values},
    )
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)
    _patch_compile_clock(monkeypatch)

    with app.app_context():
        _seed_compile_visits(spreadsheet_id)
        result = compile_controle_de_doses()

    assert [item["title"] for item in result["compiled"]] == ["08/06/2026"]
    columns = result["compiled"][0]["columns"]
    assert columns == [
        {"label": "08/06/2026 - Manhã", "doses": 3, "dogs": 2, "cats": 0, "perdas": 1},
        {"label": "08/06/2026 - Tarde", "doses": 1, "dogs": 0, "cats": 1, "perdas": 0},
    ]

    writes = {}
    for body in fake.value_updates:
        for item in body["data"]:
            writes[item["range"]] = item["values"][0][0]
    # Manhã na primeira coluna livre (C), Tarde na seguinte (D).
    assert writes["'Controle de doses'!C5"] == "08/06/2026 - Manhã"
    assert writes["'Controle de doses'!C6"] == 3
    assert writes["'Controle de doses'!C7"] == 2
    assert writes["'Controle de doses'!C8"] == 0
    assert writes["'Controle de doses'!C9"] == 1
    assert writes["'Controle de doses'!D5"] == "08/06/2026 - Tarde"
    assert writes["'Controle de doses'!D6"] == 1
    # Totais do mês viram fórmula na coluna J.
    assert writes["'Controle de doses'!J6"] == "=SUM(B6:I6)"
    assert writes["'Controle de doses'!J9"] == "=SUM(B9:I9)"

    paint = [
        request
        for body in fake.batch_requests
        for request in body["requests"]
        if "updateSheetProperties" in request
    ]
    assert paint[-1]["updateSheetProperties"]["properties"]["sheetId"] == 555
    assert paint[-1]["updateSheetProperties"]["properties"]["tabColor"]["green"] == 1.0


def test_compile_controle_de_doses_skips_on_count_mismatch(app, monkeypatch):
    from services.sfa_service import _extract_google_sheet_id
    from services.vacina_pmo_service import DEFAULT_SHEET_URL, compile_controle_de_doses

    spreadsheet_id = _extract_google_sheet_id(DEFAULT_SHEET_URL)
    day_values = [
        ["Nome completo do tutor"] + [""] * 17,
        _day_tab_row("Maria", 3, 0, "Manhã"),  # planilha diz 3 cães; app tem 2
        _day_tab_row("José", 0, 1, "Tarde"),
    ]
    fake = _FakeDosesSheetsService(
        _compile_metadata(),
        {"Controle de doses": _doses_tab_values(), "08/06/2026": day_values},
    )
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)
    _patch_compile_clock(monkeypatch)

    with app.app_context():
        _seed_compile_visits(spreadsheet_id)
        result = compile_controle_de_doses()

    assert result["compiled"] == []
    assert any("divergentes" in item["reason"] for item in result["skipped"])
    assert fake.value_updates == []
    assert fake.batch_requests == []


def test_compile_controle_de_doses_blocks_on_dateonly_manual_column(app, monkeypatch):
    from services.sfa_service import _extract_google_sheet_id
    from services.vacina_pmo_service import DEFAULT_SHEET_URL, compile_controle_de_doses

    spreadsheet_id = _extract_google_sheet_id(DEFAULT_SHEET_URL)
    doses_values = _doses_tab_values()
    doses_values[4] = ["", "03/06/2026", "08/06/2026"]  # lançamento manual sem turno
    day_values = [
        ["Nome completo do tutor"] + [""] * 17,
        _day_tab_row("Maria", 2, 0, "Manhã"),
        _day_tab_row("José", 0, 1, "Tarde"),
    ]
    fake = _FakeDosesSheetsService(
        _compile_metadata(),
        {"Controle de doses": doses_values, "08/06/2026": day_values},
    )
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)
    _patch_compile_clock(monkeypatch)

    with app.app_context():
        _seed_compile_visits(spreadsheet_id)
        result = compile_controle_de_doses()

    assert result["compiled"] == []
    assert any("sem turno" in item["reason"] for item in result["skipped"])
    assert fake.value_updates == []


def test_compile_controle_de_doses_inserts_column_when_month_is_full(app, monkeypatch):
    from services.sfa_service import _extract_google_sheet_id
    from services.vacina_pmo_service import DEFAULT_SHEET_URL, compile_controle_de_doses

    spreadsheet_id = _extract_google_sheet_id(DEFAULT_SHEET_URL)
    doses_values = _doses_tab_values()
    # Vagas B..I todas ocupadas por outros dias; o dia novo precisa de coluna inserida.
    doses_values[4] = [""] + [f"{n:02d}/06/2026 - Manhã" for n in range(1, 8)] + ["07/06/2026 - Tarde"]
    doses_values[5] = ["Doses utilizadas:"] + ["5"] * 8 + ["40"]
    doses_values[6] = ["Cachorros:"] + ["4"] * 8 + ["32"]
    doses_values[7] = ["Gatos:"] + ["1"] * 8 + ["8"]
    doses_values[8] = ["Perdas:"] + ["0"] * 8 + ["0"]
    day_values = [
        ["Nome completo do tutor"] + [""] * 17,
        _day_tab_row("Maria", 2, 0, "Manhã"),
    ]
    fake = _FakeDosesSheetsService(
        _compile_metadata(),
        {"Controle de doses": doses_values, "08/06/2026": day_values},
    )
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)
    _patch_compile_clock(monkeypatch)

    with app.app_context():
        from models import PmoVaccinationAnimal

        visit = PmoVaccinationVisit(
            spreadsheet_id=spreadsheet_id,
            sheet_gid="555",
            sheet_title="08/06/2026",
            source_row=2,
            tutor_name="Maria",
            password="PMOA0001",
            shift="Manha",
            losses=0,
        )
        db.session.add(visit)
        db.session.flush()
        db.session.add_all([
            PmoVaccinationAnimal(visit=visit, position=1, name="Rex", species="cao", status="vacinado"),
            PmoVaccinationAnimal(visit=visit, position=2, name="Bolt", species="cao", status="vacinado"),
        ])
        db.session.commit()
        result = compile_controle_de_doses()

    assert result["compiled"], result["skipped"]
    inserts = [
        request
        for body in fake.batch_requests
        for request in body["requests"]
        if "insertDimension" in request
    ]
    assert len(inserts) == 1
    assert inserts[0]["insertDimension"]["range"]["startIndex"] == 9
    writes = {}
    for body in fake.value_updates:
        for item in body["data"]:
            writes[item["range"]] = item["values"][0][0]
    # O dia novo entra na coluna J (inserida antes do total, que vira K).
    assert writes["'Controle de doses'!J5"] == "08/06/2026 - Manhã"
    assert writes["'Controle de doses'!J6"] == 2
    assert writes["'Controle de doses'!K6"] == "=SUM(B6:J6)"


def test_compile_controle_de_doses_dry_run_writes_nothing(app, monkeypatch):
    from services.sfa_service import _extract_google_sheet_id
    from services.vacina_pmo_service import DEFAULT_SHEET_URL, compile_controle_de_doses

    spreadsheet_id = _extract_google_sheet_id(DEFAULT_SHEET_URL)
    day_values = [
        ["Nome completo do tutor"] + [""] * 17,
        _day_tab_row("Maria", 2, 0, "Manhã"),
        _day_tab_row("José", 0, 1, "Tarde"),
    ]
    fake = _FakeDosesSheetsService(
        _compile_metadata(),
        {"Controle de doses": _doses_tab_values(), "08/06/2026": day_values},
    )
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)
    _patch_compile_clock(monkeypatch)

    with app.app_context():
        _seed_compile_visits(spreadsheet_id)
        result = compile_controle_de_doses(dry_run=True)

    assert result["dryRun"] is True
    assert [item["title"] for item in result["compiled"]] == ["08/06/2026"]
    assert fake.value_updates == []
    assert fake.batch_requests == []


def _compile_metadata_with_green_day():
    metadata = _compile_metadata()
    metadata["sheets"][1]["properties"]["tabColor"] = {"green": 1.0}  # 08/06/2026
    return metadata


def test_compile_include_compiled_completes_green_tab_preserving_manual_perdas(app, monkeypatch):
    from services.sfa_service import _extract_google_sheet_id
    from services.vacina_pmo_service import DEFAULT_SHEET_URL, compile_controle_de_doses

    spreadsheet_id = _extract_google_sheet_id(DEFAULT_SHEET_URL)
    doses_values = _doses_tab_values()
    # Manhã já compilada à mão com 1 perda (que o app não conhece); falta a Tarde.
    doses_values[4] = ["", "08/06/2026 - Manhã"]
    doses_values[5] = ["Doses utilizadas:", "3", "", "", "", "", "", "", "", "3"]
    doses_values[6] = ["Cachorros:", "2"]
    doses_values[7] = ["Gatos:", "0"]
    doses_values[8] = ["Perdas:", "1"]
    day_values = [
        ["Nome completo do tutor"] + [""] * 17,
        _day_tab_row("Maria", 2, 0, "Manhã"),
        _day_tab_row("José", 0, 1, "Tarde"),
    ]
    fake = _FakeDosesSheetsService(
        _compile_metadata_with_green_day(),
        {"Controle de doses": doses_values, "08/06/2026": day_values},
    )
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)
    _patch_compile_clock(monkeypatch)

    with app.app_context():
        _seed_compile_visits(spreadsheet_id, losses_manha=0)

        # Sem include_compiled a aba verde nem entra na conta.
        default_result = compile_controle_de_doses()
        assert default_result["compiled"] == []
        assert default_result["unchanged"] == []
        assert fake.value_updates == []

        result = compile_controle_de_doses(include_compiled=True)

    assert [item["title"] for item in result["compiled"]] == ["08/06/2026"]
    # Só a Tarde foi lançada; a Manhã já estava idêntica (com a perda manual preservada).
    assert result["compiled"][0]["columns"] == [
        {"label": "08/06/2026 - Tarde", "doses": 1, "dogs": 0, "cats": 1, "perdas": 0},
    ]
    writes = {}
    for body in fake.value_updates:
        for item in body["data"]:
            writes[item["range"]] = item["values"][0][0]
    assert writes["'Controle de doses'!C5"] == "08/06/2026 - Tarde"
    assert "'Controle de doses'!B5" not in writes  # coluna da Manhã ficou intocada
    assert "'Controle de doses'!B9" not in writes  # perda manual não foi zerada
    # Aba já era verde: nenhuma repintura.
    paints = [
        request
        for body in fake.batch_requests
        for request in body["requests"]
        if "updateSheetProperties" in request
    ]
    assert paints == []


def test_compile_include_compiled_respects_typo_date_label(app, monkeypatch):
    from services.sfa_service import _extract_google_sheet_id
    from services.vacina_pmo_service import DEFAULT_SHEET_URL, compile_controle_de_doses

    spreadsheet_id = _extract_google_sheet_id(DEFAULT_SHEET_URL)
    doses_values = _doses_tab_values()
    # Rótulo manual com a data digitada errado ("0806/2026" ≈ 08/06/2026).
    doses_values[4] = ["", "0806/2026"]
    doses_values[5] = ["Doses utilizadas:", "4", "", "", "", "", "", "", "", "4"]
    day_values = [
        ["Nome completo do tutor"] + [""] * 17,
        _day_tab_row("Maria", 2, 0, "Manhã"),
        _day_tab_row("José", 0, 1, "Tarde"),
    ]
    fake = _FakeDosesSheetsService(
        _compile_metadata_with_green_day(),
        {"Controle de doses": doses_values, "08/06/2026": day_values},
    )
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)
    _patch_compile_clock(monkeypatch)

    with app.app_context():
        _seed_compile_visits(spreadsheet_id)
        result = compile_controle_de_doses(include_compiled=True)

    assert result["compiled"] == []
    assert any("sem turno" in item["reason"] for item in result["skipped"])
    assert fake.value_updates == []


def test_compile_include_compiled_lists_up_to_date_day_as_unchanged(app, monkeypatch):
    from services.sfa_service import _extract_google_sheet_id
    from services.vacina_pmo_service import DEFAULT_SHEET_URL, compile_controle_de_doses

    spreadsheet_id = _extract_google_sheet_id(DEFAULT_SHEET_URL)
    doses_values = _doses_tab_values()
    doses_values[4] = ["", "08/06/2026 - Manhã"]
    doses_values[5] = ["Doses utilizadas:", "3", "", "", "", "", "", "", "", "3"]
    doses_values[6] = ["Cachorros:", "2"]
    doses_values[7] = ["Gatos:", "0"]
    doses_values[8] = ["Perdas:", "1"]
    day_values = [
        ["Nome completo do tutor"] + [""] * 17,
        _day_tab_row("Maria", 2, 0, "Manhã"),
    ]
    fake = _FakeDosesSheetsService(
        _compile_metadata_with_green_day(),
        {"Controle de doses": doses_values, "08/06/2026": day_values},
    )
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service_rw", lambda: fake)
    _patch_compile_clock(monkeypatch)

    with app.app_context():
        from models import PmoVaccinationAnimal

        visit = PmoVaccinationVisit(
            spreadsheet_id=spreadsheet_id,
            sheet_gid="555",
            sheet_title="08/06/2026",
            source_row=2,
            tutor_name="Maria",
            password="PMOA0001",
            shift="Manha",
            losses=0,
        )
        db.session.add(visit)
        db.session.flush()
        db.session.add_all([
            PmoVaccinationAnimal(visit=visit, position=1, name="Rex", species="cao", status="vacinado"),
            PmoVaccinationAnimal(visit=visit, position=2, name="Bolt", species="cao", status="vacinado"),
        ])
        db.session.commit()
        result = compile_controle_de_doses(include_compiled=True)

    assert result["compiled"] == []
    assert result["unchanged"] == ["08/06/2026"]
    assert fake.value_updates == []
    assert fake.batch_requests == []


# ——— Controle de frascos —————————————————————————————————————————————————————


def _frascos_tab_values(header, doses_row):
    return [
        ["Janeiro"],
        ["Estoque:", "325"],
        ["Recebida no mês:", ""],
        [""] + header,
        ["Doses utilizadas:"] + doses_row,
        ["Cachorros:", "1"],
        ["Gatos:", "1"],
        ["Perdas:", "0"],
        [],
        ["Estoque ao final do mês:"],
    ]


def _frascos_metadata():
    return {
        "sheets": [
            {"properties": {"sheetId": 999, "title": "Controle de doses"}},
            {"properties": {"sheetId": 444, "title": "17/06/2026"}},
        ]
    }


def _patch_frascos_clock(monkeypatch, when):
    monkeypatch.setattr(vacina_pmo_service, "now_in_brazil", lambda: when)


def test_frascos_ledger_reconstructs_timeline(app, monkeypatch):
    from datetime import datetime

    from services.vacina_pmo_service import get_pmo_frascos_ledger

    fake = _FakeDosesSheetsService(
        _frascos_metadata(),
        {
            "Controle de doses": _frascos_tab_values(
                ["20/01/2026 - Manhã", "20/01/2026 - Tarde", "22/01/2026 - Manhã", "22/01/2026 - Tarde", "24/01/2026"],
                ["25", "10", "14", "21", "5", "", "", "", "75"],
            )
        },
    )
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service", lambda: fake)
    _patch_frascos_clock(monkeypatch, datetime(2026, 1, 25, 12, 0))

    with app.app_context():
        ledger = get_pmo_frascos_ledger()

    assert ledger["vialsTotal"] == 3
    assert ledger["months"] == [
        {"month": "Janeiro", "doses": 75, "vials": 3, "closes": True, "rest": 0}
    ]
    assert ledger["alerts"] == []
    assert ledger["anomalies"] == []
    assert ledger["current"]["leftover"] == 0
    assert ledger["nextScheduled"] == "17/06/2026"

    day1, day2, day3 = ledger["days"]
    # 20/01: 35 doses → abre 2 frascos, sobra 15 válida até 22/01.
    assert (day1["doses"], day1["vialsOpened"], day1["leftover"]) == (35, 2, 15)
    assert day1["leftoverValidUntil"] == "22/01/2026"
    # 22/01: usa a sobra de 15 + 1 frasco novo → sobra 5.
    assert (day2["fromLeftover"], day2["vialsOpened"], day2["leftover"]) == (15, 1, 5)
    # 24/01: usa as 5 da sobra; nada aberto.
    assert (day3["fromLeftover"], day3["vialsOpened"], day3["leftover"]) == (5, 0, 0)


def test_frascos_ledger_flags_expired_leftover_and_open_month(app, monkeypatch):
    from datetime import datetime

    from services.vacina_pmo_service import get_pmo_frascos_ledger

    fake = _FakeDosesSheetsService(
        _frascos_metadata(),
        {
            "Controle de doses": _frascos_tab_values(
                ["20/01/2026 - Manhã"],
                ["30", "", "", "", "", "", "", "", "30"],
            )
        },
    )
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service", lambda: fake)
    _patch_frascos_clock(monkeypatch, datetime(2026, 1, 25, 12, 0))

    with app.app_context():
        ledger = get_pmo_frascos_ledger()

    # 30 doses → 2 frascos, sobra 20 aberta em 20/01, válida até 22/01 — já venceu.
    assert ledger["current"]["leftover"] == 20
    assert ledger["current"]["expired"] is True
    assert any("venceu" in alert for alert in ledger["alerts"])
    # Mês aberto (não múltiplo de 25) é apontado.
    assert any("não fecham" in anomaly for anomaly in ledger["anomalies"])


def test_frascos_ledger_flags_unlabeled_column_and_midhistory_expiry(app, monkeypatch):
    from datetime import datetime

    from services.vacina_pmo_service import get_pmo_frascos_ledger

    fake = _FakeDosesSheetsService(
        _frascos_metadata(),
        {
            "Controle de doses": _frascos_tab_values(
                # Coluna B sem rótulo (com 5 doses); 20/01 abre sobra que vence
                # antes de 27/01 sem virar perda registrada.
                ["", "20/01/2026", "27/01/2026"],
                ["5", "30", "25", "", "", "", "", "", "60"],
            )
        },
    )
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service", lambda: fake)
    _patch_frascos_clock(monkeypatch, datetime(2026, 1, 28, 12, 0))

    with app.app_context():
        ledger = get_pmo_frascos_ledger()

    assert any("sem rótulo" in anomaly for anomaly in ledger["anomalies"])
    # A sobra de 20 (frasco de 20/01) venceu em 22/01 sem registro de perda.
    assert any("sem aparecer como perda" in alert for alert in ledger["alerts"])
    # 27/01 recomeça com frasco novo: 25 → 1 frasco exato, sobra 0.
    last = ledger["days"][-1]
    assert (last["fromLeftover"], last["vialsOpened"], last["leftover"]) == (0, 1, 0)


def test_pmo_clean_address_fragment_noise_and_number_words():
    from services.vacina_pmo_service import _pmo_clean_address_fragment

    # Noise removal (casa fundos, portao, apto, etc.)
    cleaned = _pmo_clean_address_fragment("Rua 1, 230, casa dos fundos (portao preto)")
    assert "fundos" not in cleaned.lower()
    assert "portao" not in cleaned.lower()
    assert "Rua 1, 230" in cleaned

    # Number words in street names
    cleaned_num = _pmo_clean_address_fragment("Rua Vinte e Quatro, 110")
    assert "Rua 24" in cleaned_num

    cleaned_av = _pmo_clean_address_fragment("Av. Três, 500")
    assert "Avenida 3" in cleaned_av


def test_two_opt_route_refinement_untangles_crossing():
    from services.vacina_pmo_service import _two_opt_route, _haversine_km

    # Origin at (0, 0)
    origin = (0.0, 0.0)

    # 4 points arranged as a square: (0, 1), (1, 1), (0, 2), (1, 2)
    # A crossed tour: origin -> (1, 2) -> (0, 1) -> (1, 1) -> (0, 2)
    class FakeVisit:
        def __init__(self, id_):
            self.id = id_
            self.source_row = id_

    v1, p1 = FakeVisit(1), (1.0, 2.0)
    v2, p2 = FakeVisit(2), (0.0, 1.0)
    v3, p3 = FakeVisit(3), (1.0, 1.0)
    v4, p4 = FakeVisit(4), (0.0, 2.0)

    crossed_route = [(v1, p1), (v2, p2), (v3, p3), (v4, p4)]
    initial_dist = _haversine_km(origin, p1) + _haversine_km(p1, p2) + _haversine_km(p2, p3) + _haversine_km(p3, p4)

    refined = _two_opt_route(origin, crossed_route)
    refined_dist = _haversine_km(origin, refined[0][1]) + sum(
        _haversine_km(refined[i][1], refined[i + 1][1]) for i in range(len(refined) - 1)
    )

    assert refined_dist <= initial_dist


def test_merge_ungeocoded_intelligently_clusters_by_bairro():
    from services.vacina_pmo_service import _merge_ungeocoded_intelligently

    class FakeVisit:
        def __init__(self, id_, address):
            self.id = id_
            self.source_row = id_
            self.address = address

    # Geocoded route visits
    g1 = FakeVisit(1, "Rua 1, 10, Centro")
    g2 = FakeVisit(2, "Rua 2, 20, Centro")
    g3 = FakeVisit(3, "Avenida 3, 30, Jardim Boa Vista")
    g4 = FakeVisit(4, "Avenida 4, 40, Jardim Boa Vista")

    # Unlocated visits: one in Centro, one in Jardim Boa Vista, one unknown
    u1 = FakeVisit(5, "Rua sem numero, s/n, Centro")
    u2 = FakeVisit(6, "Rua das Flores, s/n, Jardim Boa Vista")
    u3 = FakeVisit(7, "Chacara Santa Luzia")

    merged = _merge_ungeocoded_intelligently([g1, g2, g3, g4], [u1, u2, u3])
    ids = [v.id for v in merged]

    # u1 (Centro) should be placed right after the Centro cluster (after g2)
    # u2 (Jardim Boa Vista) should be placed right after the Jardim Boa Vista cluster (after g4)
    # u3 should be placed at the end
    assert ids.index(5) == ids.index(2) + 1
    assert ids.index(6) == ids.index(4) + 1
    assert ids[-1] == 7


def test_serialize_visit_and_preview_include_coordinates(app, monkeypatch):
    from services.vacina_pmo_service import _serialize_visit, _route_preview_item
    from models.pmo import PmoVaccinationVisit

    # O link do painel usa o ponto confiável (atlas ou conferido) do endereço.
    monkeypatch.setattr(vacina_pmo_service, "_pmo_link_coords", lambda address: (-21.055, -47.888))
    with app.app_context():
        visit = PmoVaccinationVisit(
            spreadsheet_id="sheet-1",
            sheet_gid="123",
            sheet_title="Dia 1",
            source_row=2,
            tutor_name="Maria Silva",
            address="Rua 1, 100, Centro",
            password="PMOA1234",
            geocode_lat=-21.055,
            geocode_lng=-47.888,
            geocode_address_key=vacina_pmo_service._pmo_geocode_cache_key("Rua 1, 100, Centro"),
        )

        serialized = _serialize_visit(visit)
        assert serialized["lat"] == -21.055
        assert serialized["lng"] == -47.888
        assert serialized["geocoded"] is True

        preview_item = _route_preview_item(visit, (-21.055, -47.888), 1)
        assert preview_item["lat"] == -21.055
        assert preview_item["lng"] == -47.888
        assert preview_item["located"] is True


# ——— Painel: lista de animais vacinados ——————————————————————————————————————


def _pmo_visit_with_animals(sheet_title, tutor, animals, *, vaccine_date=None, source_row=2):
    """Cria uma visita com animais já com o status pedido."""
    from models import PmoVaccinationAnimal

    visit = PmoVaccinationVisit(
        spreadsheet_id="sheet-painel",
        sheet_gid="1",
        sheet_title=sheet_title,
        source_row=source_row,
        tutor_name=tutor,
        address="Rua A, 10, Centro",
        phone1="16999990000",
        password="PMOA0001",
        vaccine_date=vaccine_date,
    )
    db.session.add(visit)
    db.session.flush()
    for position, (name, species, status) in enumerate(animals, start=1):
        db.session.add(
            PmoVaccinationAnimal(
                visit=visit,
                position=position,
                name=name,
                species=species,
                status=status,
            )
        )
    db.session.commit()
    return visit


def test_vacinados_ordena_do_mais_recente_ao_mais_antigo(app):
    from services.vacina_pmo_service import get_vacina_pmo_vacinados

    with app.app_context():
        db.drop_all()
        db.create_all()
        _pmo_visit_with_animals(
            "10/06/2026", "Ana", [("Rex", "cao", "vacinado")], vaccine_date=date(2026, 6, 10)
        )
        _pmo_visit_with_animals(
            "20/06/2026",
            "Bia",
            [("Mel", "gato", "vacinado")],
            vaccine_date=date(2026, 6, 20),
            source_row=3,
        )
        _pmo_visit_with_animals(
            "01/06/2026",
            "Caio",
            [("Thor", "cao", "vacinado")],
            vaccine_date=date(2026, 6, 1),
            source_row=4,
        )

        recentes = get_vacina_pmo_vacinados(order="recentes")["animals"]
        assert [a["animal_name"] for a in recentes] == ["Mel", "Rex", "Thor"]

        antigos = get_vacina_pmo_vacinados(order="antigos")["animals"]
        assert [a["animal_name"] for a in antigos] == ["Thor", "Rex", "Mel"]

        # A data mostrada é a do dia da dose, não a de hoje.
        assert recentes[0]["vaccine_date"] == "20/06/2026"
        assert recentes[0]["expiry_date"] == "20/06/2027"


def test_vacinados_mostra_quem_ficou_sem_data_em_vez_de_sumir(app):
    """Vacinado em aba sem data (Encaixes) precisa aparecer, não desaparecer."""
    from services.vacina_pmo_service import get_vacina_pmo_vacinados

    with app.app_context():
        db.drop_all()
        db.create_all()
        _pmo_visit_with_animals(
            "15/06/2026", "Ana", [("Rex", "cao", "vacinado")], vaccine_date=date(2026, 6, 15)
        )
        _pmo_visit_with_animals(
            "Encaixes", "Bia", [("Mel", "gato", "vacinado")], vaccine_date=None, source_row=3
        )

        payload = get_vacina_pmo_vacinados()
        assert payload["counts"]["todos"] == 2
        assert payload["counts"]["sem_data"] == 1
        nomes = [a["animal_name"] for a in payload["animals"]]
        assert "Mel" in nomes
        # Quem está sem data vai para o fim da lista, nunca no meio das datadas.
        assert nomes[-1] == "Mel"

        so_sem_data = get_vacina_pmo_vacinados(status="sem_data")["animals"]
        assert [a["animal_name"] for a in so_sem_data] == ["Mel"]


def test_vacinados_filtra_por_busca_e_pagina(app):
    from services.vacina_pmo_service import get_vacina_pmo_vacinados

    with app.app_context():
        db.drop_all()
        db.create_all()
        _pmo_visit_with_animals(
            "10/06/2026",
            "Ana Souza",
            [("Rex", "cao", "vacinado"), ("Mel", "gato", "vacinado")],
            vaccine_date=date(2026, 6, 10),
        )
        _pmo_visit_with_animals(
            "11/06/2026",
            "Bia Lima",
            [("Thor", "cao", "vacinado")],
            vaccine_date=date(2026, 6, 11),
            source_row=3,
        )

        por_tutor = get_vacina_pmo_vacinados(query="ana souza")
        assert por_tutor["total"] == 2
        assert por_tutor["counts"]["todos"] == 3  # contadores olham a campanha inteira

        primeira = get_vacina_pmo_vacinados(per_page=2)
        assert len(primeira["animals"]) == 2
        assert primeira["hasMore"] is True
        segunda = get_vacina_pmo_vacinados(per_page=2, page=2)
        assert len(segunda["animals"]) == 1
        assert segunda["hasMore"] is False


def test_vacinados_conta_ja_imunizado_pela_data_da_dose_anterior(app):
    from services.vacina_pmo_service import PMO_STATUS_ALREADY_IMMUNE, get_vacina_pmo_vacinados
    from models import PmoVaccinationAnimal

    with app.app_context():
        db.drop_all()
        db.create_all()
        visit = _pmo_visit_with_animals(
            "10/06/2026",
            "Ana",
            [("Rex", "cao", PMO_STATUS_ALREADY_IMMUNE)],
            vaccine_date=date(2026, 6, 10),
        )
        animal = PmoVaccinationAnimal.query.filter_by(visit_id=visit.id).one()
        animal.immune_since = date(2026, 1, 5)
        db.session.commit()

        payload = get_vacina_pmo_vacinados()
        row = payload["animals"][0]
        # A data válida é a da dose antiga: carimbar a visita adiantaria a
        # proteção em meses que ninguém aplicou.
        assert row["vaccine_date"] == "05/01/2026"
        assert row["applied_here"] is False
        assert payload["counts"]["imunizados"] == 1
        assert payload["counts"]["aplicadas"] == 0


def test_cobertura_summary_bate_com_a_lista_de_vacinados(app):
    from services.vacina_pmo_service import (
        get_vacina_pmo_cobertura_summary,
        get_vacina_pmo_vacinados,
    )

    with app.app_context():
        db.drop_all()
        db.create_all()
        _pmo_visit_with_animals(
            "10/06/2026", "Ana", [("Rex", "cao", "vacinado")], vaccine_date=date(2026, 6, 10)
        )
        _pmo_visit_with_animals(
            "Encaixes", "Bia", [("Mel", "gato", "vacinado")], vaccine_date=None, source_row=3
        )

        resumo = get_vacina_pmo_cobertura_summary()
        counts = get_vacina_pmo_vacinados(per_page=1)["counts"]
        assert resumo["total"] == counts["todos"] == 2
        assert resumo["sem_data"] == 1


def test_vacinados_deduplica_animais_em_multiplas_visitas(app):
    """O mesmo animal presente em Agendadas (imunizado) e num dia (vacinado) aparece uma só vez."""
    from services.vacina_pmo_service import get_vacina_pmo_vacinados

    with app.app_context():
        db.drop_all()
        db.create_all()

        # Visita 1: aba do dia 17/09/2026, onde Toni tomou a vacina
        _pmo_visit_with_animals(
            "17/09/2026",
            "Lucas Silva",
            [("Toni", "cao", "vacinado")],
            vaccine_date=date(2026, 9, 17),
            source_row=2,
        )
        # Visita 2: aba Agendadas, onde Toni ficou como 'imunizado' pelo sistema
        _pmo_visit_with_animals(
            "Agendadas",
            "Lucas Silva",
            [("Toni", "cao", "imunizado")],
            vaccine_date=None,
            source_row=5,
        )

        payload = get_vacina_pmo_vacinados()
        assert payload["counts"]["todos"] == 1
        assert payload["counts"]["aplicadas"] == 1
        assert payload["counts"]["imunizados"] == 0
        assert len(payload["animals"]) == 1

        pet = payload["animals"][0]
        assert pet["animal_name"] == "Toni"
        assert pet["vaccine_date"] == "17/09/2026"
        assert pet["applied_here"] is True
        assert pet["sheet_title"] == "17/09/2026"


def test_vacinados_prioriza_nome_real_sobre_nome_provisorio_e_une_por_animal_id(app):
    """Quando o animal tinha nome provisório 'Cao 1' em Agendadas mas tem nome real 'Mayla' via animal_id."""
    from services.vacina_pmo_service import get_vacina_pmo_vacinados
    from models import Animal, Species

    with app.app_context():
        db.drop_all()
        db.create_all()

        user = User(name="Mariuza", email="mariuza@example.com", phone="16999990000")
        user.set_password("PMOA0001")
        species = Species(name="Cachorro")
        db.session.add_all([user, species])
        db.session.flush()
        real_pet = Animal(name="Mayla", species=species, user_id=user.id, status="ativo")
        db.session.add(real_pet)
        db.session.commit()

        # Visita 1: 16/09/2026, onde foi vacinado como Mayla
        v1 = _pmo_visit_with_animals(
            "16/09/2026",
            "Mariuza Alves",
            [("Mayla", "cao", "vacinado")],
            vaccine_date=date(2026, 9, 16),
            source_row=2,
        )
        v1.animals[0].animal_id = real_pet.id

        # Visita 2: Agendadas, onde ficou como 'Cao 1' (provisório) e imunizado
        v2 = _pmo_visit_with_animals(
            "Agendadas",
            "Mariuza Alves",
            [("Cao 1", "cao", "imunizado")],
            vaccine_date=None,
            source_row=10,
        )
        v2.animals[0].animal_id = real_pet.id
        db.session.commit()

        payload = get_vacina_pmo_vacinados()
        assert payload["counts"]["todos"] == 1
        assert payload["counts"]["aplicadas"] == 1
        assert len(payload["animals"]) == 1

        pet = payload["animals"][0]
        assert pet["animal_name"] == "Mayla"
        assert pet["applied_here"] is True


def test_vacinados_nao_mescla_animais_diferentes_da_mesma_casa(app):
    """Pets diferentes do mesmo tutor (ex: Mia e Luna) NÃO podem ser agrupados juntos."""
    from services.vacina_pmo_service import get_vacina_pmo_vacinados

    with app.app_context():
        db.drop_all()
        db.create_all()

        _pmo_visit_with_animals(
            "17/09/2026",
            "Joice Caroline",
            [("Mia", "cao", "vacinado"), ("Luna", "cao", "vacinado")],
            vaccine_date=date(2026, 9, 17),
        )

        payload = get_vacina_pmo_vacinados()
        assert payload["counts"]["todos"] == 2
        assert payload["counts"]["caes"] == 2
        names = {a["animal_name"] for a in payload["animals"]}
        assert names == {"Mia", "Luna"}


def test_vacinados_nao_mescla_animais_homonimos_de_casas_diferentes(app):
    """Animais com o mesmo nome em tutores/endereços diferentes permanecem separados."""
    from services.vacina_pmo_service import get_vacina_pmo_vacinados

    with app.app_context():
        db.drop_all()
        db.create_all()

        v1 = _pmo_visit_with_animals(
            "17/09/2026",
            "Carlos Drummond",
            [("Thor", "cao", "vacinado")],
            vaccine_date=date(2026, 9, 17),
            source_row=2,
        )
        v1.address = "Rua das Flores, 10, Centro"
        v1.phone1 = "16999991111"

        v2 = _pmo_visit_with_animals(
            "17/09/2026",
            "Machado de Assis",
            [("Thor", "cao", "vacinado")],
            vaccine_date=date(2026, 9, 17),
            source_row=3,
        )
        v2.address = "Avenida Principal, 900, Jardim Primavera"
        v2.phone1 = "16988882222"
        db.session.commit()

        payload = get_vacina_pmo_vacinados()
        assert payload["counts"]["todos"] == 2
        assert payload["counts"]["caes"] == 2
        assert len(payload["animals"]) == 2


def test_painel_le_a_aba_de_doses_uma_vez_para_resumo_e_frascos(app, monkeypatch):
    """Resumo e frascos saem do mesmo snapshot — uma leitura, não quatro."""
    from datetime import datetime

    from services.vacina_pmo_service import (
        get_controle_de_doses_summary,
        get_pmo_frascos_ledger,
    )

    fake = _FakeDosesSheetsService(
        _frascos_metadata(),
        {
            "Controle de doses": _frascos_tab_values(
                ["20/01/2026 - Manhã"], ["25", "", "", "", "", "", "", "", "25"]
            )
        },
    )
    calls = {"n": 0}

    def counting_service():
        calls["n"] += 1
        return fake

    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service", counting_service)
    _patch_frascos_clock(monkeypatch, datetime(2026, 1, 25, 12, 0))

    with app.app_context():
        vacina_pmo_service.invalidate_pmo_painel_caches()
        doses = get_controle_de_doses_summary()
        ledger = get_pmo_frascos_ledger()

    # Uma chamada para listar as abas e uma para ler os valores; a segunda
    # função reaproveita as duas.
    assert calls["n"] == 2
    assert doses["totals"]["doses"] == 25
    assert ledger["vialsTotal"] == 1


def test_atualizar_forca_releitura_da_planilha(app, monkeypatch):
    from datetime import datetime

    from services.vacina_pmo_service import get_controle_de_doses_summary

    fake = _FakeDosesSheetsService(
        _frascos_metadata(),
        {
            "Controle de doses": _frascos_tab_values(
                ["20/01/2026 - Manhã"], ["25", "", "", "", "", "", "", "", "25"]
            )
        },
    )
    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service", lambda: fake)
    _patch_frascos_clock(monkeypatch, datetime(2026, 1, 25, 12, 0))

    with app.app_context():
        vacina_pmo_service.invalidate_pmo_painel_caches()
        assert get_controle_de_doses_summary()["totals"]["doses"] == 25

        fake.values_by_title["Controle de doses"] = _frascos_tab_values(
            ["20/01/2026 - Manhã"], ["50", "", "", "", "", "", "", "", "50"]
        )
        # Com cache, o painel continua no snapshot anterior…
        assert get_controle_de_doses_summary()["totals"]["doses"] == 25
        # …e o botão Atualizar (use_cache=False) traz o número novo.
        assert get_controle_de_doses_summary(use_cache=False)["totals"]["doses"] == 50


def test_painel_abre_sem_tocar_na_planilha(app, client, monkeypatch):
    """A casca do painel não pode depender da API do Google para renderizar."""

    def explode():
        raise AssertionError("o painel não deve ler a planilha no request da página")

    monkeypatch.setattr(vacina_pmo_service, "_get_sheets_service", explode)

    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = User(name="Admin Painel", email="admin-painel@example.com", role="admin")
        admin.set_password("senha")
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id

    _pmo_login(client, admin_id)
    response = client.get("/vacina-pmo/painel")

    assert response.status_code == 200
    assert "Animais vacinados" in response.get_data(as_text=True)


def test_endpoint_de_vacinados_responde_na_ordem_pedida(app, client):
    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = User(name="Admin Lista", email="admin-lista@example.com", role="admin")
        admin.set_password("senha")
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id
        _pmo_visit_with_animals(
            "10/06/2026", "Ana", [("Rex", "cao", "vacinado")], vaccine_date=date(2026, 6, 10)
        )
        _pmo_visit_with_animals(
            "20/06/2026",
            "Bia",
            [("Mel", "gato", "vacinado")],
            vaccine_date=date(2026, 6, 20),
            source_row=3,
        )

    _pmo_login(client, admin_id)
    payload = client.get("/vacina-pmo/painel/vacinados?order=antigos").get_json()

    assert payload["success"] is True
    assert [a["animal_name"] for a in payload["animals"]] == ["Rex", "Mel"]
    assert payload["counts"]["todos"] == 2


# ——— Frascos do dia (sobra herdada + frascos abertos) ————————————————————————


def _pmo_dia(sheet_title, animais, *, losses=0, shift="Manha", source_row=2):
    """Uma visita num dia da campanha, com os animais já no status pedido."""
    from models import PmoVaccinationAnimal

    visit = PmoVaccinationVisit(
        spreadsheet_id=vacina_pmo_service._pmo_spreadsheet_id(),
        sheet_gid="1",
        sheet_title=sheet_title,
        source_row=source_row,
        tutor_name=f"Tutor {source_row}",
        password="PMOA0001",
        shift=shift,
        losses=losses,
    )
    db.session.add(visit)
    db.session.flush()
    for position, (name, species, status) in enumerate(animais, start=1):
        db.session.add(
            PmoVaccinationAnimal(
                visit=visit, position=position, name=name, species=species, status=status
            )
        )
    db.session.commit()
    return visit


def _vacinados(quantidade, especie="cao"):
    return [(f"Pet {i}", especie, "vacinado") for i in range(quantidade)]


def test_frascos_do_dia_abre_o_minimo_e_passa_a_sobra_adiante(app):
    from services.vacina_pmo_service import get_pmo_dia_frascos

    with app.app_context():
        db.drop_all()
        db.create_all()
        # 20/01: 30 doses → 2 frascos (50), sobra 20 válida até 22/01.
        _pmo_dia("20/01/2026", _vacinados(30))
        # 22/01: 25 doses → usa as 20 da sobra e abre 1 frasco; sobra 20.
        _pmo_dia("22/01/2026", _vacinados(25), source_row=3)

        dia1 = get_pmo_dia_frascos("2026-01-20")
        assert (dia1["leftoverStart"], dia1["vialsOpened"], dia1["used"]) == (0, 2, 30)
        assert dia1["leftoverEnd"] == 20
        assert dia1["leftoverEndValidUntil"] == "22/01/2026"

        dia2 = get_pmo_dia_frascos("2026-01-22")
        assert dia2["leftoverStart"] == 20
        assert dia2["leftoverOpenedOn"] == "20/01/2026"
        assert dia2["vialsOpened"] == 1
        assert dia2["available"] == 45
        assert dia2["leftoverEnd"] == 20


def test_frascos_do_dia_contam_perdas_como_dose_usada(app):
    from services.vacina_pmo_service import get_pmo_dia_frascos

    with app.app_context():
        db.drop_all()
        db.create_all()
        _pmo_dia("20/01/2026", _vacinados(20), losses=5)

        dia = get_pmo_dia_frascos("2026-01-20")
        assert dia["used"] == 25
        assert dia["losses"] == 5
        assert dia["vialsOpened"] == 1
        assert dia["leftoverEnd"] == 0


def test_frascos_do_dia_somam_manha_e_tarde_no_mesmo_frasco(app):
    """A sobra da manhã atravessa para a tarde: um frasco, não dois."""
    from services.vacina_pmo_service import get_pmo_dia_frascos

    with app.app_context():
        db.drop_all()
        db.create_all()
        _pmo_dia("20/01/2026", _vacinados(10), shift="Manha", source_row=2)
        _pmo_dia("20/01/2026", _vacinados(8), shift="Tarde", source_row=3)

        dia = get_pmo_dia_frascos("2026-01-20")
        assert dia["used"] == 18
        assert dia["vialsOpened"] == 1
        assert dia["leftoverEnd"] == 7
        assert dia["byShift"]["Manha"]["dogs"] == 10
        assert dia["byShift"]["Tarde"]["dogs"] == 8


def test_sobra_vencida_nao_atravessa_e_vira_aviso(app):
    from services.vacina_pmo_service import get_pmo_dia_frascos

    with app.app_context():
        db.drop_all()
        db.create_all()
        _pmo_dia("20/01/2026", _vacinados(5))  # 1 frasco, sobra 20 até 22/01
        _pmo_dia("30/01/2026", _vacinados(5), source_row=3)

        dia = get_pmo_dia_frascos("2026-01-30")
        assert dia["leftoverStart"] == 0  # a sobra de 20 venceu no caminho
        assert dia["vialsOpened"] == 1
        assert any("venceram" in alert for alert in dia["alerts"])


def test_dia_sem_marcacao_ainda_mostra_a_sobra_que_herdou(app):
    """O dia de hoje aparece antes de qualquer animal ser marcado."""
    from services.vacina_pmo_service import get_pmo_dia_frascos

    with app.app_context():
        db.drop_all()
        db.create_all()
        _pmo_dia("20/01/2026", _vacinados(5))  # sobra 20 até 22/01
        _pmo_dia("21/01/2026", [("Pet", "cao", "pendente")], source_row=3)

        dia = get_pmo_dia_frascos("2026-01-21")
        assert dia["used"] == 0
        assert dia["leftoverStart"] == 20
        assert dia["vialsOpened"] == 0
        assert dia["remaining"] == 20


def test_vacinador_corrige_sobra_e_frascos_e_volta_ao_automatico(app):
    from services.vacina_pmo_service import get_pmo_dia_frascos, save_pmo_dia_frascos

    with app.app_context():
        db.drop_all()
        db.create_all()
        _pmo_dia("20/01/2026", _vacinados(30))

        # Um frasco quebrou: abriu 3 em vez dos 2 que a conta pede.
        ajustado = save_pmo_dia_frascos("2026-01-20", vials_opened=3, note="frasco quebrou")
        assert ajustado["vialsOpened"] == 3
        assert ajustado["vialsSource"] == "manual"
        assert ajustado["vialsOpenedAuto"] == 2
        assert ajustado["available"] == 75
        assert ajustado["leftoverEnd"] == 45
        assert ajustado["note"] == "frasco quebrou"

        # Campo em branco devolve o dia ao cálculo automático.
        voltou = save_pmo_dia_frascos("2026-01-20", vials_opened="", note="")
        assert voltou["vialsOpened"] == 2
        assert voltou["vialsSource"] == "auto"
        assert get_pmo_dia_frascos("2026-01-20")["vialsSource"] == "auto"


def test_correcao_de_sobra_recalcula_os_dias_seguintes(app):
    from services.vacina_pmo_service import get_pmo_dia_frascos, save_pmo_dia_frascos

    with app.app_context():
        db.drop_all()
        db.create_all()
        _pmo_dia("20/01/2026", _vacinados(30))
        _pmo_dia("21/01/2026", _vacinados(10), source_row=3)

        # Sem ajuste: 21/01 herda 20 e não abre frasco.
        assert get_pmo_dia_frascos("2026-01-21")["vialsOpened"] == 0

        # A sobra foi descartada: quem chega no dia 21 não tem nada na mão.
        save_pmo_dia_frascos("2026-01-21", leftover_start=0)
        dia = get_pmo_dia_frascos("2026-01-21")
        assert dia["leftoverStart"] == 0
        assert dia["leftoverStartSource"] == "manual"
        assert dia["vialsOpened"] == 1


def test_frascos_insuficientes_viram_alerta_em_vez_de_sobra_negativa(app):
    from services.vacina_pmo_service import save_pmo_dia_frascos

    with app.app_context():
        db.drop_all()
        db.create_all()
        _pmo_dia("20/01/2026", _vacinados(30))

        dia = save_pmo_dia_frascos("2026-01-20", vials_opened=1)
        assert dia["leftoverEnd"] == 0
        assert any("Faltam 5 dose" in alert for alert in dia["alerts"])


def test_dica_de_agendamento_avisa_quando_a_sobra_vence_antes_do_proximo_dia(app):
    from services.vacina_pmo_service import get_pmo_dia_frascos

    with app.app_context():
        db.drop_all()
        db.create_all()
        _pmo_dia("20/01/2026", _vacinados(5))  # sobra 20, vale até 22/01
        _pmo_dia("30/01/2026", [("Pet", "cao", "pendente")], source_row=3)

        dia = get_pmo_dia_frascos("2026-01-20")
        assert dia["nextDay"] == "30/01/2026"
        assert "vence em 22/01/2026" in dia["planningHint"]
        assert "antecipe" in dia["planningHint"]


def test_endpoint_de_frascos_do_dia_le_e_grava(app, client):
    with app.app_context():
        db.drop_all()
        db.create_all()
        admin = User(name="Admin Frascos", email="admin-frascos@example.com", role="admin")
        admin.set_password("senha")
        db.session.add(admin)
        db.session.commit()
        admin_id = admin.id
        _pmo_dia("20/01/2026", _vacinados(30))

    _pmo_login(client, admin_id)

    lido = client.get("/vacina-pmo/dia/2026-01-20/frascos").get_json()
    assert lido["success"] is True
    assert lido["stock"]["vialsOpened"] == 2

    gravado = client.post(
        "/vacina-pmo/dia/2026-01-20/frascos", json={"vials_opened": 3}
    ).get_json()
    assert gravado["stock"]["vialsOpened"] == 3
    assert gravado["stock"]["vialsSource"] == "manual"

    invalido = client.post("/vacina-pmo/dia/2026-01-20/frascos", json={"vials_opened": -1})
    assert invalido.status_code == 400

    aba_sem_data = client.get("/vacina-pmo/dia/Encaixes/frascos")
    assert aba_sem_data.status_code == 400


def test_sync_acompanha_a_aba_de_solicitacoes_mesmo_renomeada():
    """O sync periódico precisa ler a aba de solicitações com o nome atual.

    A lista de abas acompanhadas era literal e só continha "solicitacoes":
    depois do renome na planilha, o sync parou de ler as solicitações — elas
    não chegavam ao banco nem ao compilado de status da aba mestre.
    """
    from scripts.sync_pmo_master_status_notes import _should_sync_sheet

    assert _should_sync_sheet("Solicitacoes de vacina")
    assert _should_sync_sheet("Solicitações de Vacina")
    assert _should_sync_sheet("Solicitacoes")
    assert _should_sync_sheet("Encaixes")
    assert not _should_sync_sheet("Controle de doses")
    assert not _should_sync_sheet("Solicitacoes Castracao")


def test_sync_le_a_aba_resolvida_e_ignora_as_duplicadas():
    """O sync lê a aba que o app usa AGORA, não a lista fixa de apelidos.

    Renomeada para um nome desconhecido, a aba ainda é encontrada pelo
    cabeçalho e recebe as solicitações — o sync precisa ler a mesma. E as
    cópias que ficaram para trás não podem ser lidas: a mesma solicitação
    viraria duas visitas e dois matches no compilado de status.
    """
    from scripts.sync_pmo_master_status_notes import _should_sync_sheet

    resolvida = {"fila de vacinacao"}
    assert _should_sync_sheet("Fila de vacinação", request_titles=resolvida)
    assert not _should_sync_sheet("Solicitacoes", request_titles=resolvida)
    assert not _should_sync_sheet("Solicitacoes de vacina", request_titles=resolvida)
    # As demais abas de fila seguem valendo, com ou sem aba resolvida.
    assert _should_sync_sheet("Encaixes", request_titles=resolvida)
    assert _should_sync_sheet("11/08/2026", request_titles=resolvida)
    assert not _should_sync_sheet("Controle de doses", request_titles=resolvida)


def test_reconcile_dry_run_nao_cria_aba_nem_reescreve_cabecalho(app, monkeypatch):
    """Simulação não toca na planilha, nem quando falta a aba de solicitações."""
    fake_service = _FakeReconcileSheetsService({"Vacinação 2026": [["Nome completo do tutor"]]})
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.delenv("PMO_VACCINE_REQUEST_SHEET_TITLE", raising=False)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        result = reconcile_pmo_request_sheets(apply=False)

    assert result["canonical"] == ""
    assert result["moved"] == 0
    assert list(fake_service.sheets) == ["Vacinação 2026"]


def test_historico_do_morador_encontra_aba_renomeada_pelo_gid(app, client):
    """Aba renomeada para nome desconhecido: o histórico acha pelo gid."""
    with app.app_context():
        user = User(
            name="Tutor Gid",
            email="tutor-gid@example.com",
            phone="+5516999999994",
        )
        user.set_password("PMOA9994")
        species = Species(name="Cachorro")
        db.session.add_all([user, species])
        db.session.flush()
        db.session.add(Animal(name="Lunna", user_id=user.id, species=species, status="ativo"))
        # Solicitação antiga, gravada quando a aba ainda tinha nome conhecido.
        db.session.add(
            PmoVaccinationVisit(
                spreadsheet_id="request-sheet",
                sheet_gid="321",
                sheet_title="Solicitacoes de vacina",
                source_row=2,
                tutor_name=user.name,
                address="Rua antiga, 1, Centro",
                phone1=user.phone,
                dogs=1,
                cats=0,
                password="PMOA9994",
                public_token="token-aba-conhecida",
                tutor_user_id=user.id,
            )
        )
        # Solicitação nova, gravada depois de a aba virar "Fila de vacinação":
        # mesmo gid, título que não está em nenhum apelido conhecido.
        db.session.add(
            PmoVaccinationVisit(
                spreadsheet_id="request-sheet",
                sheet_gid="321",
                sheet_title="Fila de vacinação",
                source_row=3,
                tutor_name=user.name,
                address="Rua nova, 2, Centro",
                phone1=user.phone,
                dogs=1,
                cats=0,
                password="PMOA9994",
                public_token="token-aba-renomeada",
                tutor_user_id=user.id,
            )
        )
        db.session.commit()

    client.post("/login", data={"login": "tutor-gid@example.com", "password": "PMOA9994"})
    response = client.get("/vacina-pmo/solicitar")

    assert response.status_code == 200
    assert b"token-aba-conhecida" in response.data
    assert b"token-aba-renomeada" in response.data


def _pmo_request_row_full(tutor, carimbo, animais, *, user_id="", dogs="1", atendida=False):
    row = [""] * 18
    row[0] = tutor
    row[1] = "Rua 20"
    row[2] = "1107"
    row[4] = "Jardim Benini"
    row[5] = "16999999999"
    row[7] = dogs
    row[8] = "0"
    row[9] = animais
    row[10] = "Turno preferencial: Manha"
    if atendida:
        row[11] = "11/08/2026"
        row[12] = "1"
    row[15] = carimbo
    row[16] = "PetOrlandia"
    row[17] = str(user_id)
    return row


def test_reconcile_reune_inscricoes_repetidas_do_mesmo_morador(app, monkeypatch):
    """Mesma pessoa inscrita várias vezes vira uma linha só, com o último envio.

    Dois cliques no botão, ou o morador voltando para corrigir um dado,
    rendiam uma linha por envio e a equipe via a mesma casa repetida na fila.
    """
    fake_service = _FakeReconcileSheetsService(
        {
            "Solicitacoes de vacina": [
                PMO_REQUEST_HEADERS,
                _pmo_request_row_full("Gislene Pimenta", "22/08/2026 18:31:08", "Jujuba", user_id="4522"),
                _pmo_request_row_full("Juliana Santos", "01/09/2026 16:48:47", "Bela", user_id="2"),
                _pmo_request_row_full(
                    "Gislene Pimenta", "22/08/2026 18:35:25", "Caramelo, Jujuba",
                    user_id="4522", dogs="2",
                ),
                _pmo_request_row_full("Juliana Santos", "03/09/2026 23:51:40", "Bela, Duds", user_id="2"),
                _pmo_request_row_full("Juliana Santos", "03/09/2026 23:51:42", "Bela, Duds", user_id="2"),
            ]
        }
    )
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.delenv("PMO_VACCINE_REQUEST_SHEET_TITLE", raising=False)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        result = reconcile_pmo_request_sheets()

    assert result["merged"] == 3
    linhas = fake_service.sheets["Solicitacoes de vacina"][1:]
    linhas = [linha for linha in linhas if any(str(c).strip() for c in linha)]
    assert len(linhas) == 2

    # A posição é a da primeira inscrição: quem chegou antes não perde a vez.
    gislene, juliana = linhas
    assert gislene[0] == "Gislene Pimenta"
    assert juliana[0] == "Juliana Santos"

    # O conteúdo é o do último envio.
    assert gislene[9] == "Caramelo, Jujuba"
    assert gislene[7] == "2"
    assert gislene[15] == "22/08/2026 18:35:25"
    assert juliana[9] == "Bela, Duds"
    assert juliana[15] == "03/09/2026 23:51:42"

    # E a observação diz quantas vezes a pessoa se inscreveu, e quando foi a 1ª.
    assert "2 envios (1º em 22/08/2026 18:31:08)" in gislene[10]
    assert "3 envios (1º em 01/09/2026 16:48:47)" in juliana[10]
    assert "Turno preferencial: Manha" in juliana[10]


def test_reconcile_nao_funde_linha_ja_atendida(app, monkeypatch):
    """Linha com trabalho de campo é histórico: não funde nem muda de lugar."""
    fake_service = _FakeReconcileSheetsService(
        {
            "Solicitacoes de vacina": [
                PMO_REQUEST_HEADERS,
                _pmo_request_row_full(
                    "Gislene Pimenta", "10/06/2026 09:00:00", "Jujuba",
                    user_id="4522", atendida=True,
                ),
                _pmo_request_row_full("Gislene Pimenta", "22/08/2026 18:31:08", "Jujuba", user_id="4522"),
                _pmo_request_row_full("Gislene Pimenta", "22/08/2026 18:35:25", "Caramelo", user_id="4522"),
            ]
        }
    )
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.delenv("PMO_VACCINE_REQUEST_SHEET_TITLE", raising=False)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        result = reconcile_pmo_request_sheets()

    linhas = [l for l in fake_service.sheets["Solicitacoes de vacina"][1:] if any(str(c).strip() for c in l)]
    assert result["merged"] == 1
    # A visita de junho continua de pé, sozinha; as duas pendentes viram uma.
    assert len(linhas) == 2
    assert linhas[0][11] == "11/08/2026"
    assert linhas[1][9] == "Caramelo"


def test_reconcile_fusao_e_idempotente(app, monkeypatch):
    fake_service = _FakeReconcileSheetsService(
        {
            "Solicitacoes de vacina": [
                PMO_REQUEST_HEADERS,
                _pmo_request_row_full("Gislene Pimenta", "22/08/2026 18:31:08", "Jujuba", user_id="4522"),
                _pmo_request_row_full("Gislene Pimenta", "22/08/2026 18:35:25", "Caramelo", user_id="4522"),
            ]
        }
    )
    monkeypatch.setattr("services.vacina_pmo_service._get_sheets_service_rw", lambda: fake_service)
    monkeypatch.delenv("PMO_VACCINE_REQUEST_SHEET_TITLE", raising=False)
    monkeypatch.setenv("PMO_VACCINE_SHEET_URL", "https://docs.google.com/spreadsheets/d/test-sheet-id/edit")

    with app.app_context():
        primeiro = reconcile_pmo_request_sheets()
        segundo = reconcile_pmo_request_sheets()

    assert primeiro["merged"] == 1
    assert segundo["merged"] == 0
    linhas = [l for l in fake_service.sheets["Solicitacoes de vacina"][1:] if any(str(c).strip() for c in l)]
    assert len(linhas) == 1
    # A marca de envios não se acumula a cada passagem.
    assert linhas[0][10].count("envios") == 1
    assert "2 envios" in linhas[0][10]


@pytest.mark.parametrize("address,expected", [
    ("Rua 10, 372, A, Jardim Boa Vista", (-20.716036, -47.877456)),
    ("Rua 3, 2117, Jardim Recreio", (-20.724743, -47.902234)),
    ("Avenida 19, 293, Fundo, Gruta", (-20.723626, -47.899248)),
    ("Rua 1, 1749, Jardim Nova Orlândia", (-20.723346, -47.898932)),
    ("Rua 8, 1272, A", (-20.716456, -47.868552)),
    ("Avenida 8, 1475, Centro", (-20.712097, -47.889819)),
])
def test_morning_cnefe_reference_overrides_stale_navigation_cache(app, monkeypatch, address, expected):
    key = vacina_pmo_service._pmo_geocode_cache_key(address)
    monkeypatch.setattr(vacina_pmo_service, "_PMO_ROUTE_COORDS_CACHE", {key: (-20.70, -47.90)})
    visit = PmoVaccinationVisit(address=address, geocode_lat=-20.70, geocode_lng=-47.90,
                               geocode_address_key=key)
    with app.app_context():
        row = vacina_pmo_service._serialize_visit(visit)
        assert (row["lat"], row["lng"]) == expected
        assert vacina_pmo_service._pmo_geocode_address(address) == expected
        assert vacina_pmo_service._pmo_geocode_visit(visit) == expected
        assert (visit.geocode_lat, visit.geocode_lng) == expected


def test_morning_reference_does_not_match_neighboring_house():
    for address in ["Rua 10, 3720, Boa Vista", "Rua 3, 21170", "Rua 8, 1272, B", "Rua 8, 1272"]:
        assert vacina_pmo_service._pmo_lookup_verified_coords(address) is None


@pytest.mark.parametrize(
    "note, shift, expected",
    [
        ("Eu seguro - ir por último. A partir das 10:30", "Manha", ("last", "")),
        ("Ir primeiro e ligar antes. ", "Tarde", ("first", "")),
        ("Uma pessoa só segura ", "Tarde", ("", "")),
        ("A partir das 10:30", "Manha", ("last", "")),
        ("A partir das 9h", "Manha", ("", "")),
        ("Só estou em casa até as 9h", "Manha", ("first", "")),
        ("Só depois das 17h", "Tarde", ("", "horário fora da janela do turno: depois das 17h")),
    ],
)
def test_preferencia_de_horario_e_ordem_vem_da_observacao(note, shift, expected):
    assert vacina_pmo_service._pmo_visit_route_preference(note, shift) == expected


def _rota_26_11():
    base = (-20.721685, -47.881885)
    casas = {
        "Beatriz": (-20.71585, -47.87902),
        "Maria Jose": (-20.70947, -47.86551),
        "Adriana": (-20.71745, -47.87562),
        "Elza": (-20.71128, -47.87581),
        "Solange": (-20.71071, -47.87377),
    }
    items = [(SimpleNamespace(id=i, name=nome), coords) for i, (nome, coords) in enumerate(casas.items(), start=1)]
    return base, items


def test_rota_testa_todas_as_ordens_com_volta_e_respeita_o_ultimo(monkeypatch):
    monkeypatch.setattr(vacina_pmo_service, "_pmo_driving_matrix", lambda points: None)
    base, items = _rota_26_11()
    solange = items[-1][0]
    # Solange aparece primeiro na lista, mas pediu para ser a última.
    ordem = vacina_pmo_service._pmo_best_round_trip(base, [items[-1], *items[:-1]], {solange.id: "last"})
    assert ordem[-1] is solange

    pontos = dict((v.id, c) for v, c in items)

    def volta(seq):
        caminho = [base, *(pontos[v.id] for v in seq), base]
        return sum(vacina_pmo_service._pmo_grid_km(a, b) for a, b in zip(caminho, caminho[1:]))

    livres = [v for v, _ in items[:-1]]
    melhor = min(volta([*p, solange]) for p in itertools.permutations(livres))
    assert volta(ordem) == pytest.approx(melhor)


def test_rota_usa_tempo_de_carro_quando_o_google_responde(monkeypatch):
    base, items = _rota_26_11()
    items = items[:3]
    # Matriz artificial: 0 -> 3 -> 1 -> 2 -> 0 é a única volta barata.
    caro = 100.0
    matriz = [[caro] * 4 for _ in range(4)]
    for a, b in ((0, 3), (3, 1), (1, 2), (2, 0)):
        matriz[a][b] = 1.0
    monkeypatch.setattr(vacina_pmo_service, "_pmo_driving_matrix", lambda points: matriz)
    ordem = vacina_pmo_service._pmo_best_round_trip(base, items, {})
    assert [v.name for v in ordem] == ["Adriana", "Beatriz", "Maria Jose"]


def test_primeiro_e_ultimo_valem_tambem_para_casa_sem_gps():
    a, b, c = (SimpleNamespace(id=i) for i in (1, 2, 3))
    assert vacina_pmo_service._pmo_apply_route_positions([a, b, c], {3: "first", 1: "last"}) == [c, b, a]
