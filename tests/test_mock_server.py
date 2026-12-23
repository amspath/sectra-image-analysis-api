from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest

from sectra_client import SectraClient
from sectra_client.mock_server import MockSectraServer
from sectra_client.schemas import (
    AdaptedResult,
    Patch,
    PatchContent,
    PatchResultContent,
    Point,
    PrimitiveResultContent,
    Result,
    ResultData,
    ResultResponse,
    Status,
)
from sectra_client.utils.errors import SectraRequestError

APP, SLIDE = "my-app", "slide-1"


@pytest.fixture
def mock() -> Iterator[MockSectraServer]:
    with MockSectraServer().run(port=0) as server:
        yield server


@pytest.fixture
def client(mock: MockSectraServer) -> Iterator[SectraClient]:
    with SectraClient(mock.url, mock.token, _allow_http=True) as client:
        yield client


def panel(allow_verify: bool = True) -> PatchResultContent:
    return PatchResultContent(
        content=PatchContent(
            description="",
            polygons=[],
            patches=[Patch(tag=0, position=Point(x=0.5, y=0.5), sortKeyValue=0)],
            actions=[],
            tags=["Tumor"],
            patchSize=128,
            magnification=1,
            statuses={"allowVerify": Status(value=allow_verify)},
        )
    )


def create(client: SectraClient, content: PatchResultContent | PrimitiveResultContent) -> ResultResponse:
    data = ResultData(result=content)
    return client.create_results(APP, Result(slideId=SLIDE, displayResult="v1", applicationVersion="1", data=data))


@pytest.fixture
def created(client: SectraClient) -> ResultResponse:
    return create(client, panel())


def write(client: SectraClient, current: ResultResponse, text: str) -> ResultResponse:
    fields = current.model_dump(exclude={"id"}) | {"displayResult": text}
    return client.update_results(APP, current.id, AdaptedResult(**fields))


def refusal(client: SectraClient, current: ResultResponse) -> int:
    with pytest.raises(SectraRequestError) as error:
        write(client, current, "refused")
    return error.value.status_code


def test_a_write_with_the_current_version_is_accepted(mock, client, created):
    second = write(client, created, "v2")
    third = write(client, second, "v3")
    assert len({created.versionId, second.versionId, third.versionId}) == 3
    assert mock.get_results(APP, SLIDE) == [third]


def test_a_write_with_an_outdated_version_gets_409(mock, client, created):
    second = write(client, created, "v2")
    assert refusal(client, created) == 409
    assert mock.get_results(APP, SLIDE) == [second]


def test_one_of_many_simultaneous_writes_is_accepted(client, created):
    def status(_: int) -> int:
        try:
            write(client, created, "v2")
        except SectraRequestError as e:
            return e.status_code
        return 200

    with ThreadPoolExecutor(8) as pool:
        assert sorted(pool.map(status, range(8))) == [200] + [409] * 7


def test_a_write_to_a_verified_result_gets_403(mock, client, created):
    second = write(client, created, "v2")
    mock.verify_result(APP, created.id)
    assert refusal(client, second) == 403
    assert refusal(client, created) == 403
    assert mock.get_results(APP, SLIDE) == [second]


def test_verifying_one_result_leaves_others_writable(mock, client, created):
    other = client.create_results(APP, Result(**created.model_dump(exclude={"id", "versionId"})))
    mock.verify_result(APP, created.id)
    assert write(client, other, "v2").displayResult == "v2"


@pytest.mark.parametrize("content", [PrimitiveResultContent(content=[]), panel(allow_verify=False)])
def test_only_a_panel_that_allows_it_can_be_verified(mock, client, content):
    result = create(client, content)
    with pytest.raises(ValueError):
        mock.verify_result(APP, result.id)
    assert write(client, result, "v2").displayResult == "v2"


def test_a_deleted_result_is_gone(mock, client, created):
    mock.verify_result(APP, created.id)
    mock.delete_result(APP, created.id)
    assert mock.get_results(APP, SLIDE) == []
    assert refusal(client, created) == 404
    with pytest.raises(SectraRequestError) as error:
        client.get_result_by_result_id(APP, created.id)
    assert error.value.status_code == 404


@pytest.mark.parametrize("method", ["verify_result", "delete_result"])
def test_an_unknown_result_raises(mock, method):
    with pytest.raises(KeyError):
        getattr(mock, method)(APP, 1)
