"""Unit tests for pyreadyhome."""

from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import stat
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from pyreadyhome import (
    AuthenticationError,
    ChargingStartError,
    ChargingStopError,
    ChargingTimeoutError,
    ConnectorNotFoundError,
    EmailConfirmationRequiredError,
    ReadyHomeClient,
    cli,
    extract_evse_id,
    normalize_evse_id,
)
from pyreadyhome.config import DEFAULT_LOGIN_TOKEN


def _mock_response(status_code: int = 200, payload: dict[str, Any] | None = None, text: str = "") -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text or json.dumps(payload or {})
    resp.json.return_value = payload or {}
    resp.raise_for_status = MagicMock()
    if status_code >= 400:
        import requests

        resp.raise_for_status.side_effect = requests.HTTPError(f"HTTP {status_code}")
    return resp


class TestQrParsing(unittest.TestCase):
    def test_extract_evse_id_raw_and_url(self) -> None:
        self.assertEqual(extract_evse_id("CH*WWZ*E123456"), "CH*WWZ*E123456")
        self.assertEqual(
            extract_evse_id("https://wwz.beenergised.cloud/qr/CH*WWZ*E00123*1"),
            "CH*WWZ*E00123*1",
        )
        self.assertEqual(extract_evse_id("CHWWZE123456"), "CHWWZE123456")
        self.assertIsNone(extract_evse_id("https://example.com/no-evse-here"))
        self.assertEqual(normalize_evse_id("  https://x.ch/?id=DE*HTB*E999  "), "DE*HTB*E999")


class TestReadyHomeClient(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_session = MagicMock()
        self.client = ReadyHomeClient(session=self.mock_session)

    def test_login_sends_init_token_and_stores_tokens(self) -> None:
        self.mock_session.post.return_value = _mock_response(
            200,
            {
                "data": {
                    "initSession": {
                        "__typename": "SessionAuthenticationResponse",
                        "sessionToken": "sess-123",
                        "refreshToken": "ref-456",
                    }
                }
            },
        )

        tokens = self.client.login("user@example.com", "secret")
        self.assertEqual(tokens.session_token, "sess-123")
        self.assertEqual(tokens.refresh_token, "ref-456")
        self.assertEqual(self.client.session_token, "sess-123")
        self.assertEqual(self.client.refresh_token, "ref-456")

        _, kwargs = self.mock_session.post.call_args
        self.assertEqual(kwargs["headers"]["Authorization"], f"Bearer {DEFAULT_LOGIN_TOKEN}")
        self.assertEqual(kwargs["json"]["operationName"], "initSession")
        self.assertEqual(
            kwargs["json"]["variables"],
            {"username": "user@example.com", "password": "secret"},
        )

    def test_login_email_confirmation_required(self) -> None:
        self.mock_session.post.return_value = _mock_response(
            200,
            {
                "data": None,
                "errors": [
                    {
                        "message": "Email confirmation required",
                        "extensions": {"code": "EMAIL_CONFIRMATION_REQUIRED"},
                    }
                ],
            },
        )

        with self.assertRaises(EmailConfirmationRequiredError):
            self.client.login("user@example.com", "secret")

    def test_401_triggers_renew_session_and_retries(self) -> None:
        self.client.session_token = "expired-sess"
        self.client.refresh_token = "old-ref"

        self.mock_session.post.side_effect = [
            _mock_response(401, text="Unauthorized"),
            _mock_response(
                200,
                {
                    "data": {
                        "renewSession": {
                            "__typename": "SessionAuthenticationResponse",
                            "sessionToken": "new-sess",
                            "refreshToken": "new-ref",
                        }
                    }
                },
            ),
            _mock_response(200, {"data": {"contact": {"id": "c1", "email": "u@example.com"}}}),
        ]

        user = self.client.get_user()
        self.assertEqual(user["id"], "c1")
        self.assertEqual(self.client.session_token, "new-sess")
        self.assertEqual(self.client.refresh_token, "new-ref")

        calls = self.mock_session.post.call_args_list
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0].kwargs["headers"]["Authorization"], "Bearer expired-sess")
        self.assertEqual(calls[1].kwargs["headers"]["Authorization"], "Bearer old-ref")
        self.assertEqual(calls[1].kwargs["json"]["operationName"], "renewSession")
        self.assertEqual(calls[2].kwargs["headers"]["Authorization"], "Bearer new-sess")

    def test_get_connector_by_evse_id_and_not_found(self) -> None:
        self.client.anon_session_token = "anon-sess"
        self.mock_session.post.return_value = _mock_response(
            200,
            {
                "data": {
                    "connectorByEvseId": {
                        "id": "conn-1",
                        "label": "1",
                        "evseId": "CH*WWZ*E1001",
                        "status": {"simple": "Available"},
                        "connectorType": {"maxPowerRating": 22.0, "plugType": "TYPE_2"},
                        "sortOrder": 1,
                        "cp": {"id": "cp-1", "publicName": "Garage Spot 1", "status": {"simple": "Available"}},
                    }
                }
            },
        )

        connector = self.client.get_connector_by_evse_id("https://qr.wwz.ch/CH*WWZ*E1001")
        self.assertEqual(connector.id, "conn-1")
        self.assertEqual(connector.evse_id, "CH*WWZ*E1001")
        self.assertEqual(connector.status, "Available")
        self.assertEqual(connector.cp.public_name, "Garage Spot 1")
        self.assertEqual(
            self.mock_session.post.call_args.kwargs["headers"]["Authorization"],
            "Bearer anon-sess",
        )

        self.mock_session.post.return_value = _mock_response(200, {"data": {"connectorByEvseId": None}})
        with self.assertRaises(ConnectorNotFoundError):
            self.client.get_connector_by_evse_id("CH*WWZ*E9999")

    def test_get_connectors_batch_single_request_and_partial_errors(self) -> None:
        self.client.anon_session_token = "anon-sess"
        self.assertEqual(self.client.get_connectors_batch(), {})
        self.mock_session.post.assert_not_called()

        self.mock_session.post.return_value = _mock_response(
            200,
            {
                "errors": [{"message": "Could not find a connector with ID: missing"}],
                "data": {
                    "c0": {
                        "id": "conn-1",
                        "label": "1",
                        "evseId": "CH*WWZ*E1001",
                        "status": {"simple": "Available"},
                        "cp": {
                            "id": "cp-1",
                            "publicName": "Garage 1",
                            "connectors": [
                                {"id": "conn-1", "label": "1", "evseId": "CH*WWZ*E1001", "status": {"simple": "Available"}},
                                {"id": "conn-1b", "label": "2", "evseId": "CH*WWZ*E1002", "status": {"simple": "Occupied"}},
                            ],
                        },
                    },
                    "c1": None,
                },
            },
        )

        res = self.client.get_connectors_batch(
            evse_ids=["https://qr.wwz.ch/CH*WWZ*E1001"],
            connector_ids=["missing"],
        )
        self.mock_session.post.assert_called_once()
        payload = self.mock_session.post.call_args.kwargs["json"]
        self.assertEqual(payload["operationName"], "batchConnectors")
        self.assertEqual(payload["variables"], {"c0": "CH*WWZ*E1001", "c1": "missing"})
        self.assertIn("c0: connectorByEvseId", payload["query"])
        self.assertIn("c1: connector(", payload["query"])
        self.assertEqual(set(res.keys()), {"conn-1", "conn-1b"})
        self.assertEqual(res["conn-1"].status, "Available")
        self.assertEqual(res["conn-1b"].status, "Occupied")
        self.assertEqual(res["conn-1b"].cp.public_name, "Garage 1")

    def test_login_anonymous_stores_tokens_side_by_side(self) -> None:
        self.client.session_token = "user-sess"
        self.client.refresh_token = "user-ref"
        self.mock_session.post.return_value = _mock_response(
            200,
            {
                "data": {
                    "initAnonymousSession": {
                        "__typename": "SessionAuthenticationResponse",
                        "sessionToken": "anon-sess",
                        "refreshToken": "anon-ref",
                    }
                }
            },
        )

        tokens = self.client.login_anonymous()
        self.assertEqual(tokens.session_token, "anon-sess")
        self.assertEqual(tokens.refresh_token, "anon-ref")
        self.assertEqual(self.client.anon_session_token, "anon-sess")
        self.assertEqual(self.client.anon_refresh_token, "anon-ref")
        self.assertEqual(self.client.session_token, "user-sess")
        self.assertEqual(self.client.refresh_token, "user-ref")

        _, kwargs = self.mock_session.post.call_args
        self.assertEqual(kwargs["headers"]["Authorization"], f"Bearer {DEFAULT_LOGIN_TOKEN}")
        self.assertEqual(kwargs["json"]["operationName"], "initAnonymousSession")

    def test_anon_method_never_uses_user_token_and_auto_inits_anon(self) -> None:
        self.client.session_token = "user-sess"
        self.client.refresh_token = "user-ref"
        self.client.anon_session_token = None
        self.mock_session.post.side_effect = [
            _mock_response(
                200,
                {
                    "data": {
                        "initAnonymousSession": {
                            "sessionToken": "auto-anon-sess",
                            "refreshToken": "auto-anon-ref",
                        }
                    }
                },
            ),
            _mock_response(
                200,
                {"data": {"connector": {"id": "conn-1", "status": {"simple": "Available"}}}},
            ),
        ]

        connector = self.client.get_connector("conn-1")
        self.assertEqual(connector.id, "conn-1")
        self.assertEqual(self.client.anon_session_token, "auto-anon-sess")
        self.assertEqual(self.client.session_token, "user-sess")

        calls = self.mock_session.post.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].kwargs["headers"]["Authorization"], f"Bearer {DEFAULT_LOGIN_TOKEN}")
        self.assertEqual(calls[0].kwargs["json"]["operationName"], "initAnonymousSession")
        self.assertEqual(calls[1].kwargs["headers"]["Authorization"], "Bearer auto-anon-sess")
        self.assertEqual(calls[1].kwargs["json"]["operationName"], "connectorById")

    def test_anon_401_renews_anon_session_without_touching_user_tokens(self) -> None:
        self.client.session_token = "user-sess"
        self.client.refresh_token = "user-ref"
        self.client.anon_session_token = "expired-anon"
        self.client.anon_refresh_token = "old-anon-ref"
        self.mock_session.post.side_effect = [
            _mock_response(401, text="Unauthorized"),
            _mock_response(
                200,
                {
                    "data": {
                        "renewSession": {
                            "sessionToken": "new-anon-sess",
                            "refreshToken": "new-anon-ref",
                        }
                    }
                },
            ),
            _mock_response(
                200,
                {"data": {"connector": {"id": "conn-1", "status": {"simple": "Available"}}}},
            ),
        ]

        connector = self.client.get_connector("conn-1")
        self.assertEqual(connector.id, "conn-1")
        self.assertEqual(self.client.anon_session_token, "new-anon-sess")
        self.assertEqual(self.client.anon_refresh_token, "new-anon-ref")
        self.assertEqual(self.client.session_token, "user-sess")
        self.assertEqual(self.client.refresh_token, "user-ref")

        calls = self.mock_session.post.call_args_list
        self.assertEqual(calls[0].kwargs["headers"]["Authorization"], "Bearer expired-anon")
        self.assertEqual(calls[1].kwargs["headers"]["Authorization"], "Bearer old-anon-ref")
        self.assertEqual(calls[2].kwargs["headers"]["Authorization"], "Bearer new-anon-sess")

    def test_user_method_never_falls_back_to_anon_token(self) -> None:
        self.client.anon_session_token = "anon-sess"
        self.client.anon_refresh_token = "anon-ref"
        self.client.session_token = None

        with self.assertRaises(AuthenticationError):
            self.client.get_active_sessions()

        self.mock_session.post.assert_not_called()

    def test_get_active_sessions_variables(self) -> None:
        self.client.session_token = "sess"
        self.mock_session.post.return_value = _mock_response(
            200,
            {
                "data": {
                    "chargelogsPaged": {
                        "pagination": {"isLastPage": True, "offset": 0, "totalCount": 1, "limit": 50},
                        "data": [
                            {
                                "id": "log-100",
                                "status": "started",
                                "sessionId": "ocpp-sess-999",
                                "energyConsumption": 4.25,
                                "connector": {
                                    "id": "conn-1",
                                    "evseId": "CH*WWZ*E1001",
                                    "status": {"simple": "Occupied"},
                                },
                            }
                        ],
                    }
                }
            },
        )

        sessions = self.client.get_active_sessions()
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0].id, "log-100")
        self.assertEqual(sessions[0].session_id, "ocpp-sess-999")
        self.assertEqual(sessions[0].energy_consumption, 4.25)

        _, kwargs = self.mock_session.post.call_args
        self.assertEqual(
            kwargs["json"]["variables"],
            {
                "pagination": {"limit": 50, "offset": 0},
                "type": "contact",
                "filter": {"status": "started"},
            },
        )

    def test_get_charger_status_merges_connector_and_session(self) -> None:
        self.client.anon_session_token = "anon-sess"
        self.client.session_token = "user-sess"
        self.mock_session.post.side_effect = [
            _mock_response(
                200,
                {
                    "data": {
                        "connectorByEvseId": {
                            "id": "conn-1",
                            "evseId": "CH*WWZ*E1001",
                            "status": {"simple": "Occupied"},
                        }
                    }
                },
            ),
            _mock_response(
                200,
                {
                    "data": {
                        "chargelogsPaged": {
                            "data": [
                                {
                                    "id": "log-100",
                                    "status": "started",
                                    "energyConsumption": 7.5,
                                    "connector": {"id": "conn-1", "evseId": "CH*WWZ*E1001"},
                                }
                            ]
                        }
                    }
                },
            ),
        ]

        status = self.client.get_charger_status(evse_id="CH*WWZ*E1001")
        self.assertTrue(status.is_charging)
        self.assertEqual(status.connector_status, "Occupied")
        self.assertEqual(status.energy_consumption, 7.5)
        self.assertEqual(status.active_session.id, "log-100")
        calls = self.mock_session.post.call_args_list
        self.assertEqual(calls[0].kwargs["headers"]["Authorization"], "Bearer anon-sess")
        self.assertEqual(calls[1].kwargs["headers"]["Authorization"], "Bearer user-sess")

    def test_get_available_cards_filters_expired(self) -> None:
        self.client.session_token = "sess"
        self.mock_session.post.return_value = _mock_response(
            200,
            {
                "data": {
                    "availableCardsForChargingProcess": [
                        {
                            "id": "card-1",
                            "tagId": "TAG-ACTIVE",
                            "label": "My Card",
                            "expiryDate": "2099-01-01T00:00:00Z",
                            "preauthRequired": False,
                            "type": "virtual",
                        },
                        {
                            "id": "card-2",
                            "tagId": "TAG-EXPIRED",
                            "label": "Old Card",
                            "expiryDate": "2020-01-01T00:00:00Z",
                            "preauthRequired": False,
                            "type": "virtual",
                        },
                    ]
                }
            },
        )

        cards = self.client.get_available_cards("conn-1")
        self.assertEqual([c.tag_id for c in cards], ["TAG-ACTIVE"])
        all_cards = self.client.get_available_cards("conn-1", include_expired=True)
        self.assertEqual([c.tag_id for c in all_cards], ["TAG-ACTIVE", "TAG-EXPIRED"])

    @patch("pyreadyhome.client.time.sleep", return_value=None)
    def test_start_charging_full_polling_flow(self, _: MagicMock) -> None:
        self.client.anon_session_token = "anon-sess"
        self.client.session_token = "user-sess"
        self.mock_session.post.side_effect = [
            # 1. Resolve EVSE-ID -> connector_id
            _mock_response(
                200,
                {"data": {"connectorByEvseId": {"id": "conn-1", "evseId": "CH*WWZ*E1001"}}},
            ),
            # 2. Fetch available cards -> pick tagId
            _mock_response(
                200,
                {
                    "data": {
                        "availableCardsForChargingProcess": [
                            {"id": "card-1", "tagId": "TAG-1", "preauthRequired": False}
                        ]
                    }
                },
            ),
            # 3. attemptStartCharging
            _mock_response(
                200,
                {
                    "data": {
                        "attemptRemoteStart": {
                            "id": "att-1",
                            "connectorId": "conn-1",
                            "status": "pending",
                            "isFailure": False,
                            "chargeLogId": None,
                        }
                    }
                },
            ),
            # 4. Poll attemptStartChargingStatus -> charge_log_attached
            _mock_response(
                200,
                {
                    "data": {
                        "remoteStartAttemptStatus": {
                            "id": "att-1",
                            "connectorId": "conn-1",
                            "status": "charge_log_attached",
                            "isFailure": False,
                            "chargeLogId": "log-555",
                        }
                    }
                },
            ),
            # 5. Poll chargeLogByID -> pending then started
            _mock_response(
                200,
                {"data": {"chargelog": {"id": "log-555", "status": "pending"}}},
            ),
            _mock_response(
                200,
                {
                    "data": {
                        "chargelog": {
                            "id": "log-555",
                            "status": "started",
                            "sessionId": "sess-555",
                            "connector": {"id": "conn-1", "evseId": "CH*WWZ*E1001"},
                        }
                    }
                },
            ),
        ]

        result = self.client.start_charging(
            evse_id="https://wwz.ch/CH*WWZ*E1001",
            poll_interval=0.01,
            timeout=5.0,
        )
        self.assertEqual(result.id, "log-555")
        self.assertEqual(result.status, "started")

        attempt_call = self.mock_session.post.call_args_list[2]
        self.assertEqual(
            attempt_call.kwargs["json"]["variables"],
            {"input": {"connectorId": "conn-1", "tagId": "TAG-1"}},
        )
        calls = self.mock_session.post.call_args_list
        self.assertEqual(calls[0].kwargs["headers"]["Authorization"], "Bearer anon-sess")
        for user_call in calls[1:]:
            self.assertEqual(user_call.kwargs["headers"]["Authorization"], "Bearer user-sess")

    @patch("pyreadyhome.client.time.sleep", return_value=None)
    def test_start_charging_failure_raises(self, _: MagicMock) -> None:
        self.client.session_token = "sess"
        self.mock_session.post.side_effect = [
            _mock_response(
                200,
                {
                    "data": {
                        "attemptRemoteStart": {
                            "id": "att-1",
                            "connectorId": "conn-1",
                            "status": "pending",
                            "isFailure": False,
                        }
                    }
                },
            ),
            _mock_response(
                200,
                {
                    "data": {
                        "remoteStartAttemptStatus": {
                            "id": "att-1",
                            "connectorId": "conn-1",
                            "status": "failed",
                            "isFailure": True,
                            "failureReason": "Connector offline",
                        }
                    }
                },
            ),
        ]

        with self.assertRaises(ChargingStartError) as ctx:
            self.client.start_charging(
                connector_id="conn-1",
                tag_id="TAG-1",
                poll_interval=0.01,
                timeout=5.0,
            )
        self.assertEqual(ctx.exception.failure_reason, "Connector offline")

    @patch("pyreadyhome.client.time.sleep", return_value=None)
    @patch("pyreadyhome.client.time.monotonic")
    def test_start_charging_timeout_raises(self, mock_mono: MagicMock, _: MagicMock) -> None:
        self.client.session_token = "sess"
        mock_mono.side_effect = [0.0, 2.0]  # deadline=1.0, immediately past deadline
        self.mock_session.post.return_value = _mock_response(
            200,
            {
                "data": {
                    "attemptRemoteStart": {
                        "id": "att-1",
                        "connectorId": "conn-1",
                        "status": "pending",
                        "isFailure": False,
                    }
                }
            },
        )

        with self.assertRaises(ChargingTimeoutError):
            self.client.start_charging(
                connector_id="conn-1",
                tag_id="TAG-1",
                poll_interval=0.01,
                timeout=1.0,
            )

    def test_stop_charging_and_stop_charger_use_chargelog_id(self) -> None:
        self.client.anon_session_token = "anon-sess"
        self.client.session_token = "user-sess"
        self.mock_session.post.side_effect = [
            # get_connector_by_evse_id
            _mock_response(
                200,
                {"data": {"connectorByEvseId": {"id": "conn-1", "evseId": "CH*WWZ*E1001"}}},
            ),
            # get_active_sessions
            _mock_response(
                200,
                {
                    "data": {
                        "chargelogsPaged": {
                            "data": [
                                {
                                    "id": "log-REAL-ID",
                                    "sessionId": "session-DO-NOT-USE",
                                    "status": "started",
                                    "connector": {"id": "conn-1", "evseId": "CH*WWZ*E1001"},
                                }
                            ]
                        }
                    }
                },
            ),
            # stopCharging
            _mock_response(
                200,
                {
                    "data": {
                        "remoteStop": {
                            "status": "ok",
                            "message": "Stopped",
                            "code": "200",
                            "title": "Success",
                        }
                    }
                },
            ),
        ]

        results = self.client.stop_charger(evse_id="CH*WWZ*E1001")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, "ok")

        stop_call = self.mock_session.post.call_args_list[2]
        self.assertEqual(stop_call.kwargs["json"]["operationName"], "stopCharging")
        self.assertEqual(stop_call.kwargs["json"]["variables"], {"transactionID": "log-REAL-ID"})
        calls = self.mock_session.post.call_args_list
        self.assertEqual(calls[0].kwargs["headers"]["Authorization"], "Bearer anon-sess")
        self.assertEqual(calls[1].kwargs["headers"]["Authorization"], "Bearer user-sess")
        self.assertEqual(calls[2].kwargs["headers"]["Authorization"], "Bearer user-sess")

    def test_stop_charger_no_active_session_raises(self) -> None:
        self.client.session_token = "sess"
        self.mock_session.post.return_value = _mock_response(
            200,
            {"data": {"chargelogsPaged": {"data": []}}},
        )
        with self.assertRaises(ChargingStopError):
            self.client.stop_charger()

    def test_client_debug_logging_logs_raw_request_and_response(self) -> None:
        self.client.anon_session_token = "anon-sess"
        raw_payload = {
            "data": {
                "connector": {
                    "id": "conn-1",
                    "label": "1",
                    "status": {"simple": "Available"},
                }
            }
        }
        resp = _mock_response(200, raw_payload, text=json.dumps(raw_payload))
        resp.headers = {"Content-Type": "application/json"}
        self.mock_session.post.return_value = resp

        with self.assertLogs("pyreadyhome.client", level="DEBUG") as cm:
            connector = self.client.get_connector("conn-1")

        self.assertEqual(connector.id, "conn-1")
        logs = "\n".join(cm.output)
        self.assertIn(">>> POST", logs)
        self.assertIn("connectorById", logs)
        self.assertIn('"conn-1"', logs)
        self.assertIn("<<< HTTP 200", logs)
        self.assertIn('"Content-Type": "application/json"', logs)
        self.assertIn(resp.text, logs)

    def test_package_version_and_default_user_agent(self) -> None:
        import importlib.metadata

        import pyreadyhome
        from pyreadyhome.config import DEFAULT_USER_AGENT

        self.assertEqual(pyreadyhome.__version__, importlib.metadata.version("pyreadyhome"))
        self.assertEqual(DEFAULT_USER_AGENT, f"pyreadyhome/{pyreadyhome.__version__}")

        self.client.anon_session_token = "anon-sess"
        self.mock_session.post.return_value = _mock_response(
            200,
            {"data": {"connector": {"id": "conn-1", "status": {"simple": "Available"}}}},
        )
        self.client.get_connector("conn-1")
        headers = self.mock_session.post.call_args.kwargs["headers"]
        self.assertEqual(headers["User-Agent"], f"pyreadyhome/{pyreadyhome.__version__}")

    def test_get_charging_points_pagination_and_hidden_filter(self) -> None:
        self.client.anon_session_token = "anon-sess"
        self.mock_session.post.side_effect = [
            _mock_response(
                200,
                {
                    "data": {
                        "cpsPagedLocationBased": {
                            "pagination": {"isLastPage": False, "offset": 0, "totalCount": 3, "limit": 2},
                            "data": [
                                {
                                    "id": "cp-1",
                                    "publicName": "Hidden Wallbox 1",
                                    "accessType": "INTERNAL",
                                    "status": {"simple": "Available"},
                                    "latitude": 47.1661,
                                    "longitude": 8.5154,
                                    "address": "Industriestrasse 5",
                                    "zip": "6312",
                                    "city": "Steinhausen",
                                    "country": "CHE",
                                    "connectors": [
                                        {
                                            "id": "conn-1",
                                            "label": "1",
                                            "status": {"simple": "Available"},
                                            "connectorType": {"plugType": "TYPE_2", "maxPowerRating": 11.0},
                                        }
                                    ],
                                },
                                {
                                    "id": "cp-2",
                                    "publicName": "Public Charger",
                                    "accessType": "ROAMING",
                                    "status": {"simple": "Occupied"},
                                    "latitude": 47.1700,
                                    "longitude": 8.5200,
                                    "connectors": [],
                                },
                            ],
                        }
                    }
                },
            ),
            _mock_response(
                200,
                {
                    "data": {
                        "cpsPagedLocationBased": {
                            "pagination": {"isLastPage": True, "offset": 2, "totalCount": 3, "limit": 2},
                            "data": [
                                {
                                    "id": "cp-3",
                                    "publicName": "Hidden Wallbox 2",
                                    "accessType": "INTERNAL",
                                    "status": {"simple": "Unavailable"},
                                    "latitude": 47.1680,
                                    "longitude": 8.5180,
                                    "connectors": [],
                                }
                            ],
                        }
                    }
                },
            ),
        ]

        cps = self.client.get_charging_points(
            47.1662,
            8.5155,
            3000.0,
            limit=2,
            hidden_only=True,
            fetch_all=True,
        )
        self.assertEqual([cp.id for cp in cps], ["cp-1", "cp-3"])
        self.assertEqual(cps[0].latitude, 47.1661)
        self.assertEqual(cps[0].longitude, 8.5154)
        self.assertEqual(self.mock_session.post.call_count, 2)
        first_vars = self.mock_session.post.call_args_list[0].kwargs["json"]["variables"]
        self.assertEqual(first_vars["ignoreMarketing"], True)
        self.assertEqual(first_vars["pagination"], {"limit": 2, "offset": 0})
        second_vars = self.mock_session.post.call_args_list[1].kwargs["json"]["variables"]
        self.assertEqual(second_vars["pagination"], {"limit": 2, "offset": 2})

    def test_charging_points_to_kml(self) -> None:
        import xml.etree.ElementTree as ET

        from pyreadyhome.kml import KML_NS, charging_points_to_kml
        from pyreadyhome.models import ChargingPoint, Connector, ConnectorType

        cps = [
            ChargingPoint(
                id="cp-1",
                public_name="Hidden Wallbox & Co",
                address="Industriestrasse 5",
                zip_code="6312",
                city="Steinhausen",
                country="CHE",
                status="Available",
                access_type="INTERNAL",
                latitude=47.1661,
                longitude=8.5154,
                connectors=(
                    Connector(
                        id="conn-1",
                        label="1",
                        evse_id="CH*WWZ*E1001",
                        status="Available",
                        connector_type=ConnectorType(plug_type="TYPE_2", max_power_rating=11.0),
                    ),
                ),
            ),
            ChargingPoint(id="cp-no-coords", public_name="No Coords", latitude=None, longitude=None),
        ]

        kml_str = charging_points_to_kml(cps)
        root = ET.fromstring(kml_str)
        ns = {"kml": KML_NS}
        placemarks = root.findall(".//kml:Placemark", ns)
        self.assertEqual(len(placemarks), 1)
        pm = placemarks[0]
        self.assertEqual(pm.findtext("kml:name", namespaces=ns), "Hidden Wallbox & Co")
        self.assertEqual(pm.findtext("kml:styleUrl", namespaces=ns), "#status-available")
        self.assertEqual(pm.findtext("kml:Point/kml:coordinates", namespaces=ns), "8.5154,47.1661,0")
        desc = pm.findtext("kml:description", namespaces=ns) or ""
        self.assertIn("Access: INTERNAL", desc)
        self.assertIn("EVSE: CH*WWZ*E1001", desc)
        self.assertIn("11 kW", desc)


class TestCli(unittest.TestCase):
    def test_cli_version(self) -> None:
        import pyreadyhome

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), self.assertRaises(SystemExit) as ctx:
            cli.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertEqual(stdout.getvalue().strip(), f"readyhome {pyreadyhome.__version__}")

    def test_cli_help(self) -> None:
        expected_commands = [
            "login",
            "connector",
            "status",
            "sessions",
            "cards",
            "start",
            "stop",
            "map",
            "help",
        ]
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("NO_COLOR", "FORCE_COLOR", "CLICOLOR_FORCE")
        }
        clean_env["COLUMNS"] = "80"

        def run_root(argv: list[str], *, raises_exit: bool) -> str:
            out = io.StringIO()
            with patch.dict(os.environ, clean_env, clear=True), contextlib.redirect_stdout(out):
                if raises_exit:
                    with self.assertRaises(SystemExit) as ctx:
                        cli.main(argv)
                    self.assertEqual(ctx.exception.code, 0)
                else:
                    self.assertEqual(cli.main(argv), 0)
            return out.getvalue()

        help_text = run_root(["--help"], raises_exit=True)
        self.assertEqual(run_root(["-h"], raises_exit=True), help_text)
        self.assertEqual(run_root(["help"], raises_exit=False), help_text)
        self.assertEqual(run_root([], raises_exit=False), help_text)
        self.assertNotIn("\033[", help_text)

        self.assertIn("commands:", help_text)
        self.assertIn("examples:", help_text)

        lines = help_text.splitlines()
        cmd_start = lines.index("commands:") + 1
        cmd_end = lines.index("", cmd_start)
        cmd_section = lines[cmd_start:cmd_end]
        self.assertEqual(cmd_section[0].strip(), "<command>")
        cmd_lines = cmd_section[1:]
        self.assertEqual(len(cmd_lines), len(expected_commands))
        for cmd, line in zip(expected_commands, cmd_lines, strict=True):
            self.assertTrue(line.startswith(f"    {cmd} "), f"Unexpected command line: {line!r}")
            self.assertTrue(line.split(None, 1)[1].strip(), f"Empty description for {cmd}: {line!r}")

        for cmd in expected_commands:
            sub_help = io.StringIO()
            with (
                patch.dict(os.environ, clean_env, clear=True),
                contextlib.redirect_stdout(sub_help),
                self.assertRaises(SystemExit) as sub_ctx,
            ):
                cli.main([cmd, "--help"])
            self.assertEqual(sub_ctx.exception.code, 0)

            sub_short = io.StringIO()
            with (
                patch.dict(os.environ, clean_env, clear=True),
                contextlib.redirect_stdout(sub_short),
                self.assertRaises(SystemExit) as short_ctx,
            ):
                cli.main([cmd, "-h"])
            self.assertEqual(short_ctx.exception.code, 0)

            sub_cmd = io.StringIO()
            with patch.dict(os.environ, clean_env, clear=True), contextlib.redirect_stdout(sub_cmd):
                self.assertEqual(cli.main(["help", cmd]), 0)

            sub_text = sub_help.getvalue()
            self.assertEqual(sub_short.getvalue(), sub_text)
            self.assertEqual(sub_cmd.getvalue(), sub_text)
            before_options = sub_text.split("options:", 1)[0]
            self.assertGreater(len(before_options.strip().splitlines()), 2)

    def test_cli_help_colors_respect_force_and_no_color(self) -> None:
        import re

        base_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("NO_COLOR", "FORCE_COLOR", "CLICOLOR_FORCE")
        }
        base_env["COLUMNS"] = "80"

        plain_root = io.StringIO()
        with patch.dict(os.environ, base_env, clear=True), contextlib.redirect_stdout(plain_root):
            self.assertEqual(cli.main(["help"]), 0)
        self.assertNotIn("\033[", plain_root.getvalue())

        plain_start = io.StringIO()
        with patch.dict(os.environ, base_env, clear=True), contextlib.redirect_stdout(plain_start):
            self.assertEqual(cli.main(["help", "start"]), 0)
        self.assertNotIn("\033[", plain_start.getvalue())

        forced_env = {**base_env, "FORCE_COLOR": "1"}
        colored_root = io.StringIO()
        with patch.dict(os.environ, forced_env, clear=True), contextlib.redirect_stdout(colored_root):
            self.assertEqual(cli.main(["help"]), 0)
        self.assertIn("\033[", colored_root.getvalue())
        self.assertEqual(re.sub(r"\x1b\[[0-9;]*m", "", colored_root.getvalue()), plain_root.getvalue())

        colored_start = io.StringIO()
        with patch.dict(os.environ, forced_env, clear=True), contextlib.redirect_stdout(colored_start):
            self.assertEqual(cli.main(["help", "start"]), 0)
        self.assertIn("\033[", colored_start.getvalue())
        self.assertEqual(re.sub(r"\x1b\[[0-9;]*m", "", colored_start.getvalue()), plain_start.getvalue())

        no_color_env = {**forced_env, "NO_COLOR": "1"}
        uncolored = io.StringIO()
        with patch.dict(os.environ, no_color_env, clear=True), contextlib.redirect_stdout(uncolored):
            self.assertEqual(cli.main([]), 0)
        self.assertEqual(uncolored.getvalue(), plain_root.getvalue())

    def test_cli_login_token_file_permissions_and_status_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            token_path = Path(tmpdir) / "tokens.json"
            stdout = io.StringIO()

            with (
                patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
                contextlib.redirect_stdout(stdout),
            ):
                instance = mock_cls.return_value.__enter__.return_value
                instance.session_token = None
                instance.refresh_token = None
                instance.anon_session_token = None
                instance.anon_refresh_token = None

                def fake_login(username: str, password: str) -> Any:
                    from pyreadyhome.models import SessionTokens

                    instance.session_token = "cli-sess"
                    instance.refresh_token = "cli-ref"
                    return SessionTokens("cli-sess", "cli-ref")

                instance.login.side_effect = fake_login
                instance.get_active_sessions.return_value = []

                code = cli.main(
                    [
                        "--username",
                        "u@example.com",
                        "--password",
                        "pw",
                        "--token-file",
                        str(token_path),
                        "--json",
                        "status",
                    ]
                )

            self.assertEqual(code, 0)
            instance.get_active_sessions.assert_called_once_with()
            self.assertEqual(json.loads(stdout.getvalue()), [])
            self.assertTrue(token_path.exists())
            mode = stat.S_IMODE(os.stat(token_path).st_mode)
            self.assertEqual(mode, 0o600)
            saved = json.loads(token_path.read_text(encoding="utf-8"))
            self.assertEqual(saved, {"session_token": "cli-sess", "refresh_token": "cli-ref"})

    def test_cli_status_human_output_and_rejects_connector_flags(self) -> None:
        from pyreadyhome.models import ChargeLog

        with tempfile.TemporaryDirectory() as tmpdir:
            token_path = Path(tmpdir) / "tokens.json"
            token_path.write_text(
                json.dumps({"session_token": "cli-sess", "refresh_token": "cli-ref"}),
                encoding="utf-8",
            )

            with patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls:
                instance = mock_cls.return_value.__enter__.return_value
                instance.session_token = "cli-sess"
                instance.refresh_token = "cli-ref"
                instance.anon_session_token = None
                instance.anon_refresh_token = None

                instance.get_active_sessions.return_value = []
                out_empty = io.StringIO()
                with contextlib.redirect_stdout(out_empty):
                    code = cli.main(["--token-file", str(token_path), "status"])
                self.assertEqual(code, 0)
                self.assertEqual(out_empty.getvalue().strip(), "Not charging (no active sessions).")

                instance.get_active_sessions.return_value = [
                    ChargeLog(
                        id="log-1",
                        status="started",
                        date_start="2026-12-13T12:00:00.000Z",
                        energy_consumption=4.2,
                    )
                ]
                out_active = io.StringIO()
                with contextlib.redirect_stdout(out_active):
                    code = cli.main(["--token-file", str(token_path), "status"])
                self.assertEqual(code, 0)
                self.assertIn("[started]", out_active.getvalue())
                self.assertIn("4.200 kWh", out_active.getvalue())
                self.assertIn("id=log-1", out_active.getvalue())

            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as ctx:
                cli.main(["status", "--evse-id", "CH*WWZ*E1001"])
            self.assertEqual(ctx.exception.code, 2)

    def test_cli_ask_password_prompts_and_logs_in(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "READYHOME_TOKEN_FILE"}
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch.dict(os.environ, env, clear=True),
            patch("pyreadyhome.cli.getpass.getpass", return_value="term-secret") as mock_getpass,
            patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
        ):
            from pyreadyhome.models import SessionTokens

            instance = mock_cls.return_value.__enter__.return_value
            instance.session_token = None
            instance.refresh_token = None
            instance.anon_session_token = None
            instance.anon_refresh_token = None

            def fake_login(username: str, password: str) -> Any:
                instance.session_token = "cli-sess"
                instance.refresh_token = "cli-ref"
                return SessionTokens("cli-sess", "cli-ref")

            instance.login.side_effect = fake_login
            instance.get_charge_history.return_value = []

            code = cli.main(["--username", "u@example.com", "--ask-password", "sessions"])

        self.assertEqual(code, 0)
        mock_getpass.assert_called_once_with("Password: ")
        instance.login.assert_called_once_with("u@example.com", "term-secret")

    def test_cli_ask_password_requires_username(self) -> None:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("READYHOME_USERNAME", "READYHOME_TOKEN_FILE")
        }
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch.dict(os.environ, env, clear=True),
            patch("pyreadyhome.cli.getpass.getpass") as mock_getpass,
            patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
        ):
            instance = mock_cls.return_value.__enter__.return_value
            instance.session_token = None
            instance.refresh_token = None

            code = cli.main(["--ask-password", "sessions"])

        self.assertEqual(code, 1)
        mock_getpass.assert_not_called()

    def test_cli_ask_password_empty_or_eof_fails_cleanly(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "READYHOME_TOKEN_FILE"}
        for side_effect in ["", EOFError()]:
            with self.subTest(side_effect=repr(side_effect)):
                with (
                    tempfile.TemporaryDirectory() as tmpdir,
                    contextlib.chdir(tmpdir),
                    patch.dict(os.environ, env, clear=True),
                    patch("pyreadyhome.cli.getpass.getpass", side_effect=[side_effect]),
                    patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
                ):
                    instance = mock_cls.return_value.__enter__.return_value
                    instance.session_token = None
                    instance.refresh_token = None

                    code = cli.main(["--username", "u@example.com", "--ask-password", "sessions"])

                self.assertEqual(code, 1)
                instance.login.assert_not_called()

    def test_cli_ask_password_skips_prompt_when_token_file_has_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, contextlib.chdir(tmpdir):
            token_path = Path(tmpdir) / "tokens.json"
            token_path.write_text(
                json.dumps({"session_token": "saved-sess", "refresh_token": "saved-ref"}),
                encoding="utf-8",
            )

            with (
                patch("pyreadyhome.cli.getpass.getpass") as mock_getpass,
                patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
            ):
                instance = mock_cls.return_value.__enter__.return_value
                instance.session_token = "saved-sess"
                instance.refresh_token = "saved-ref"
                instance.anon_session_token = None
                instance.anon_refresh_token = None
                instance.get_charge_history.return_value = []

                code = cli.main(
                    [
                        "--token-file",
                        str(token_path),
                        "--ask-password",
                        "sessions",
                    ]
                )

            self.assertEqual(code, 0)
            mock_getpass.assert_not_called()
            instance.login.assert_not_called()

    def test_cli_default_token_file_saves_and_reuses_tokens(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "READYHOME_TOKEN_FILE"}
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch.dict(os.environ, env, clear=True),
        ):
            default_path = Path(tmpdir) / ".readyhome.json"

            with patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls:
                from pyreadyhome.models import SessionTokens

                instance = mock_cls.return_value.__enter__.return_value
                instance.session_token = None
                instance.refresh_token = None
                instance.anon_session_token = None
                instance.anon_refresh_token = None

                def fake_login(username: str, password: str) -> Any:
                    instance.session_token = "def-sess"
                    instance.refresh_token = "def-ref"
                    return SessionTokens("def-sess", "def-ref")

                instance.login.side_effect = fake_login
                instance.get_charge_history.return_value = []

                code = cli.main(["--username", "u@example.com", "--password", "pw", "sessions"])

            self.assertEqual(code, 0)
            self.assertTrue(default_path.exists())
            self.assertEqual(stat.S_IMODE(os.stat(default_path).st_mode), 0o600)
            self.assertEqual(
                json.loads(default_path.read_text(encoding="utf-8")),
                {"session_token": "def-sess", "refresh_token": "def-ref"},
            )

            with patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls:
                instance = mock_cls.return_value.__enter__.return_value
                instance.session_token = "def-sess"
                instance.refresh_token = "def-ref"
                instance.anon_session_token = None
                instance.anon_refresh_token = None
                instance.get_charge_history.return_value = []

                code2 = cli.main(["sessions"])

            self.assertEqual(code2, 0)
            mock_cls.assert_called_once_with(
                session_token="def-sess",
                refresh_token="def-ref",
                anon_session_token=None,
                anon_refresh_token=None,
            )
            instance.login.assert_not_called()

    def test_cli_login_subcommand_interactive(self) -> None:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("READYHOME_USERNAME", "READYHOME_PASSWORD", "READYHOME_TOKEN_FILE")
        }
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch.dict(os.environ, env, clear=True),
            patch("builtins.input", return_value="u@example.com") as mock_input,
            patch("pyreadyhome.cli.getpass.getpass", return_value="pw") as mock_getpass,
            patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
        ):
            from pyreadyhome.models import SessionTokens

            instance = mock_cls.return_value.__enter__.return_value
            instance.session_token = None
            instance.refresh_token = None
            instance.anon_session_token = None
            instance.anon_refresh_token = None

            def fake_login(username: str, password: str) -> Any:
                instance.session_token = "login-sess"
                instance.refresh_token = "login-ref"
                return SessionTokens("login-sess", "login-ref")

            instance.login.side_effect = fake_login

            code = cli.main(["login"])

            default_path = Path(tmpdir) / ".readyhome.json"
            self.assertEqual(code, 0)
            mock_input.assert_called_once_with("Username: ")
            mock_getpass.assert_called_once_with("Password: ")
            instance.login.assert_called_once_with("u@example.com", "pw")
            self.assertTrue(default_path.exists())
            self.assertEqual(stat.S_IMODE(os.stat(default_path).st_mode), 0o600)
            self.assertEqual(
                json.loads(default_path.read_text(encoding="utf-8")),
                {"session_token": "login-sess", "refresh_token": "login-ref"},
            )

    def test_cli_login_subcommand_accepts_subcommand_username_and_overwrites(self) -> None:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("READYHOME_USERNAME", "READYHOME_PASSWORD", "READYHOME_TOKEN_FILE")
        }
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch.dict(os.environ, env, clear=True),
            patch("builtins.input") as mock_input,
            patch("pyreadyhome.cli.getpass.getpass", return_value="new-pw") as mock_getpass,
            patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
        ):
            from pyreadyhome.models import SessionTokens

            default_path = Path(tmpdir) / ".readyhome.json"
            default_path.write_text(
                json.dumps({"session_token": "old-sess", "refresh_token": "old-ref"}),
                encoding="utf-8",
            )

            instance = mock_cls.return_value.__enter__.return_value
            instance.session_token = "old-sess"
            instance.refresh_token = "old-ref"
            instance.anon_session_token = None
            instance.anon_refresh_token = None

            def fake_login(username: str, password: str) -> Any:
                instance.session_token = "fresh-sess"
                instance.refresh_token = "fresh-ref"
                return SessionTokens("fresh-sess", "fresh-ref")

            instance.login.side_effect = fake_login

            code = cli.main(["login", "--username", "u@example.com"])

            self.assertEqual(code, 0)
            mock_input.assert_not_called()
            mock_getpass.assert_called_once_with("Password: ")
            instance.login.assert_called_once_with("u@example.com", "new-pw")
            self.assertEqual(
                json.loads(default_path.read_text(encoding="utf-8")),
                {"session_token": "fresh-sess", "refresh_token": "fresh-ref"},
            )

    def test_cli_login_subcommand_json_non_interactive(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "READYHOME_TOKEN_FILE"}
        stdout = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch.dict(os.environ, env, clear=True),
            patch("builtins.input") as mock_input,
            patch("pyreadyhome.cli.getpass.getpass") as mock_getpass,
            patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
            contextlib.redirect_stdout(stdout),
        ):
            from pyreadyhome.models import SessionTokens

            instance = mock_cls.return_value.__enter__.return_value
            instance.session_token = None
            instance.refresh_token = None
            instance.anon_session_token = None
            instance.anon_refresh_token = None

            def fake_login(username: str, password: str) -> Any:
                instance.session_token = "secret-sess"
                instance.refresh_token = "secret-ref"
                return SessionTokens("secret-sess", "secret-ref")

            instance.login.side_effect = fake_login

            code = cli.main(
                ["--json", "login", "--username", "u@example.com", "--password", "pw"]
            )

        self.assertEqual(code, 0)
        mock_input.assert_not_called()
        mock_getpass.assert_not_called()
        output_text = stdout.getvalue()
        self.assertNotIn("secret-sess", output_text)
        self.assertNotIn("secret-ref", output_text)
        parsed = json.loads(output_text)
        self.assertEqual(parsed, {"authenticated": True, "token_file": ".readyhome.json"})

    def test_cli_login_subcommand_cancelled_username_fails_cleanly(self) -> None:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("READYHOME_USERNAME", "READYHOME_PASSWORD", "READYHOME_TOKEN_FILE")
        }
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch.dict(os.environ, env, clear=True),
            patch("builtins.input", side_effect=EOFError()),
            patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
        ):
            code = cli.main(["login"])
            instance = mock_cls.return_value.__enter__.return_value

        self.assertEqual(code, 1)
        instance.login.assert_not_called()

    def test_connector_from_dict_coerces_string_sort_order(self) -> None:
        from pyreadyhome.models import Connector

        self.assertEqual(Connector.from_dict({"id": "c1", "sortOrder": "1"}).sort_order, 1)
        self.assertEqual(Connector.from_dict({"id": "c2", "sortOrder": 2}).sort_order, 2)
        self.assertIsNone(Connector.from_dict({"id": "c3", "sortOrder": "bad"}).sort_order)
        self.assertIsNone(Connector.from_dict({"id": "c4", "sortOrder": None}).sort_order)

    def test_cli_sessions_filters_and_formatting(self) -> None:
        from pyreadyhome.models import ChargeLog, ChargingPoint, Connector

        sample_log = ChargeLog(
            id="log-1",
            status="stopped",
            connector=Connector(
                id="conn-1",
                evse_id=None,
                sort_order=1,
                cp=ChargingPoint(id="cp-1", public_name="Garage Spot"),
            ),
            date_start="2026-12-12T13:19:18.000Z",
            date_end="2026-12-12T14:55:10.000Z",
            energy_consumption=16.737,
            gross_amount=4.48,
            currency="CHF",
        )

        with tempfile.TemporaryDirectory() as tmpdir, contextlib.chdir(tmpdir):
            token_path = Path(tmpdir) / ".readyhome.json"
            token_path.write_text(
                json.dumps({"session_token": "sess", "refresh_token": "ref"}),
                encoding="utf-8",
            )

            stdout = io.StringIO()
            with (
                patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
                contextlib.redirect_stdout(stdout),
            ):
                instance = mock_cls.return_value.__enter__.return_value
                instance.session_token = "sess"
                instance.refresh_token = "ref"
                instance.anon_session_token = None
                instance.anon_refresh_token = None
                instance.get_charge_history.return_value = [sample_log]

                code_default = cli.main(["sessions"])
                code_started = cli.main(["sessions", "--status", "started", "--limit", "10", "--offset", "5"])
                code_stopped = cli.main(["sessions", "--status", "stopped"])

            self.assertEqual(code_default, 0)
            self.assertEqual(code_started, 0)
            self.assertEqual(code_stopped, 0)
            self.assertEqual(
                instance.get_charge_history.call_args_list[0].kwargs,
                {"limit": 50, "offset": 0, "status": None},
            )
            self.assertEqual(
                instance.get_charge_history.call_args_list[1].kwargs,
                {"limit": 10, "offset": 5, "status": "started"},
            )
            self.assertEqual(
                instance.get_charge_history.call_args_list[2].kwargs,
                {"limit": 50, "offset": 0, "status": "stopped"},
            )
            out = stdout.getvalue()
            self.assertIn("[stopped]", out)
            self.assertIn("16.737 kWh", out)
            self.assertIn("4.48 CHF", out)
            self.assertIn("Garage Spot", out)
            self.assertIn("id=log-1", out)

    def test_connector_and_cp_queries_ignore_marketing_configuration(self) -> None:
        from pyreadyhome import queries

        for query_str in (queries.CONNECTOR_BY_ID, queries.CONNECTOR_FOR_EVSEID, queries.CP_BY_ID):
            self.assertIn("ignoreMarketingConfiguration: true", query_str)
            self.assertNotIn("ignoreMarketingConfiguration: false", query_str)

        mock_session = MagicMock()
        client = ReadyHomeClient(session=mock_session, anon_session_token="anon-sess")
        mock_session.post.side_effect = [
            _mock_response(200, {"data": {"connector": {"id": "conn-1"}}}),
            _mock_response(200, {"data": {"connectorByEvseId": {"id": "conn-1"}}}),
            _mock_response(200, {"data": {"cp": {"id": "cp-1"}}}),
        ]

        client.get_connector("conn-1")
        client.get_connector_by_evse_id("CH*WWZ*E1001")
        client.get_charging_point("cp-1")

        for call in mock_session.post.call_args_list:
            self.assertIn("ignoreMarketingConfiguration: true", call.kwargs["json"]["query"])

    def test_cli_login_anonymous_preserves_user_tokens_side_by_side(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "READYHOME_TOKEN_FILE"}
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch.dict(os.environ, env, clear=True),
        ):
            default_path = Path(tmpdir) / ".readyhome.json"
            default_path.write_text(
                json.dumps({"session_token": "user-sess", "refresh_token": "user-ref"}),
                encoding="utf-8",
            )

            with patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls:
                from pyreadyhome.models import SessionTokens

                instance = mock_cls.return_value.__enter__.return_value
                instance.session_token = "user-sess"
                instance.refresh_token = "user-ref"
                instance.anon_session_token = None
                instance.anon_refresh_token = None

                def fake_login_anon() -> Any:
                    instance.anon_session_token = "anon-sess"
                    instance.anon_refresh_token = "anon-ref"
                    return SessionTokens("anon-sess", "anon-ref")

                instance.login_anonymous.side_effect = fake_login_anon

                code = cli.main(["login", "--anonymous"])

            self.assertEqual(code, 0)
            instance.login_anonymous.assert_called_once_with()
            instance.login.assert_not_called()
            self.assertEqual(stat.S_IMODE(os.stat(default_path).st_mode), 0o600)
            self.assertEqual(
                json.loads(default_path.read_text(encoding="utf-8")),
                {
                    "session_token": "user-sess",
                    "refresh_token": "user-ref",
                    "anon_session_token": "anon-sess",
                    "anon_refresh_token": "anon-ref",
                },
            )

    def test_cli_connector_uses_anon_only_without_user_auth(self) -> None:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("READYHOME_USERNAME", "READYHOME_PASSWORD", "READYHOME_TOKEN_FILE")
        }
        stdout = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch.dict(os.environ, env, clear=True),
            patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
            contextlib.redirect_stdout(stdout),
        ):
            from pyreadyhome.models import Connector

            instance = mock_cls.return_value.__enter__.return_value
            instance.session_token = None
            instance.refresh_token = None
            instance.anon_session_token = None
            instance.anon_refresh_token = None

            def fake_get_connector(connector_id: str) -> Any:
                instance.anon_session_token = "auto-anon-sess"
                instance.anon_refresh_token = "auto-anon-ref"
                return Connector(id=connector_id, status="Available")

            instance.get_connector.side_effect = fake_get_connector

            code = cli.main(["connector", "--connector-id", "conn-1"])

            default_path = Path(tmpdir) / ".readyhome.json"
            self.assertEqual(code, 0)
            instance.login.assert_not_called()
            instance.get_connector.assert_called_once_with("conn-1")
            self.assertIn("Connector: conn-1 (id=conn-1)", stdout.getvalue())
            self.assertIn("Status:    Available", stdout.getvalue())
            self.assertTrue(default_path.exists())
            self.assertEqual(
                json.loads(default_path.read_text(encoding="utf-8")),
                {
                    "anon_session_token": "auto-anon-sess",
                    "anon_refresh_token": "auto-anon-ref",
                },
            )

    def test_cli_verbose_logs_to_stderr_without_breaking_json_stdout(self) -> None:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("READYHOME_USERNAME", "READYHOME_PASSWORD", "READYHOME_TOKEN_FILE")
        }
        raw_payload = {
            "data": {
                "connector": {
                    "id": "conn-1",
                    "label": "1",
                    "status": {"simple": "Available"},
                }
            }
        }
        resp = _mock_response(200, raw_payload, text=json.dumps(raw_payload))
        resp.headers = {"Content-Type": "application/json"}
        stdout = io.StringIO()
        stderr = io.StringIO()

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch.dict(os.environ, env, clear=True),
            patch("requests.Session.post", return_value=resp),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            Path(".readyhome.json").write_text(
                json.dumps(
                    {
                        "anon_session_token": "anon-sess",
                        "anon_refresh_token": "anon-ref",
                    }
                ),
                encoding="utf-8",
            )
            code = cli.main(["-v", "--json", "connector", "--connector-id", "conn-1"])

        self.assertEqual(code, 0)
        parsed = json.loads(stdout.getvalue())
        self.assertEqual(parsed["id"], "conn-1")
        err = stderr.getvalue()
        self.assertIn(">>> POST", err)
        self.assertIn("<<< HTTP 200", err)
        self.assertIn(resp.text, err)
        self.assertEqual(logging.getLogger("pyreadyhome").handlers, [])

    def test_cli_connector_batch_and_missing_args(self) -> None:
        from pyreadyhome.models import ChargingPoint, Connector

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as ctx:
            cli.main(["connector"])
        self.assertEqual(ctx.exception.code, 2)

        c1 = Connector(
            id="conn-1",
            evse_id="CH*WWZ*E1001",
            status="Available",
            cp=ChargingPoint(id="cp-1", public_name="Garage 1"),
        )
        c2 = Connector(id="conn-2", evse_id="CH*WWZ*E1002", status="Occupied")
        c_unrequested = Connector(id="conn-3", evse_id="CH*WWZ*E1003", status="Faulted")

        stdout = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
            contextlib.redirect_stdout(stdout),
        ):
            instance = mock_cls.return_value.__enter__.return_value
            instance.session_token = None
            instance.refresh_token = None
            instance.anon_session_token = "anon-sess"
            instance.anon_refresh_token = "anon-ref"
            instance.get_connectors_batch.return_value = {
                "conn-1": c1,
                "conn-2": c2,
                "conn-3": c_unrequested,
            }

            code = cli.main(
                [
                    "connector",
                    "--evse-id",
                    "CH*WWZ*E1001",
                    "--connector-id",
                    "conn-2",
                ]
            )

        self.assertEqual(code, 0)
        instance.get_connectors_batch.assert_called_once_with(
            connector_ids=["conn-2"],
            evse_ids=["CH*WWZ*E1001"],
        )
        out_lines = stdout.getvalue().strip().splitlines()
        self.assertEqual(
            out_lines,
            [
                "CH*WWZ*E1001 (id=conn-1) | Available | Garage 1",
                "CH*WWZ*E1002 (id=conn-2) | Occupied",
            ],
        )

        json_out = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
            contextlib.redirect_stdout(json_out),
        ):
            instance = mock_cls.return_value.__enter__.return_value
            instance.session_token = None
            instance.refresh_token = None
            instance.anon_session_token = "anon-sess"
            instance.anon_refresh_token = "anon-ref"
            instance.get_connectors_batch.return_value = {"conn-1": c1, "conn-2": c2}

            code_json = cli.main(
                [
                    "--json",
                    "connector",
                    "--evse-id",
                    "CH*WWZ*E1001",
                    "--evse-id",
                    "CH*WWZ*E1002",
                ]
            )
        self.assertEqual(code_json, 0)
        parsed = json.loads(json_out.getvalue())
        self.assertEqual([item["id"] for item in parsed], ["conn-1", "conn-2"])

        partial_out = io.StringIO()
        partial_err = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            contextlib.chdir(tmpdir),
            patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
            contextlib.redirect_stdout(partial_out),
            contextlib.redirect_stderr(partial_err),
        ):
            instance = mock_cls.return_value.__enter__.return_value
            instance.session_token = None
            instance.refresh_token = None
            instance.anon_session_token = "anon-sess"
            instance.anon_refresh_token = "anon-ref"
            instance.get_connectors_batch.return_value = {"conn-1": c1}

            code_partial = cli.main(
                [
                    "connector",
                    "--connector-id",
                    "conn-1",
                    "--connector-id",
                    "conn-missing",
                ]
            )
        self.assertEqual(code_partial, 1)
        self.assertEqual(
            partial_out.getvalue().strip(),
            "CH*WWZ*E1001 (id=conn-1) | Available | Garage 1",
        )
        self.assertIn("Error: Could not find connector(s): conn-missing", partial_err.getvalue())

    def test_cli_map_kml_file_and_text_and_json_output(self) -> None:
        from pyreadyhome.models import ChargingPoint

        cps = [
            ChargingPoint(
                id="cp-1",
                public_name="Hidden Wallbox 1",
                access_type="INTERNAL",
                status="Available",
                latitude=47.1661,
                longitude=8.5154,
                address="Industriestrasse 5",
                city="Steinhausen",
            )
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            out_kml = Path(tmpdir) / "chargers.kml"
            stdout = io.StringIO()
            with (
                contextlib.chdir(tmpdir),
                patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
                contextlib.redirect_stdout(stdout),
            ):
                instance = mock_cls.return_value.__enter__.return_value
                instance.session_token = None
                instance.refresh_token = None
                instance.anon_session_token = "anon-sess"
                instance.anon_refresh_token = "anon-ref"
                instance.get_charging_points.return_value = cps

                code = cli.main(
                    [
                        "map",
                        "--lat",
                        "47.1662",
                        "--lon",
                        "8.5155",
                        "--radius",
                        "2000",
                        "--hidden-only",
                        "-o",
                        str(out_kml),
                    ]
                )

            self.assertEqual(code, 0)
            instance.get_charging_points.assert_called_once_with(
                47.1662,
                8.5155,
                2000.0,
                limit=200,
                offset=0,
                ignore_marketing_configuration=True,
                hidden_only=True,
                fetch_all=False,
            )
            self.assertTrue(out_kml.exists())
            kml_content = out_kml.read_text(encoding="utf-8")
            self.assertIn("<kml xmlns=\"http://www.opengis.net/kml/2.2\">", kml_content)
            self.assertIn("8.5154,47.1661,0", kml_content)
            self.assertIn("Wrote 1 charging point(s)", stdout.getvalue())

            text_out = io.StringIO()
            with (
                contextlib.chdir(tmpdir),
                patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
                contextlib.redirect_stdout(text_out),
            ):
                instance = mock_cls.return_value.__enter__.return_value
                instance.session_token = None
                instance.refresh_token = None
                instance.anon_session_token = "anon-sess"
                instance.anon_refresh_token = "anon-ref"
                instance.get_charging_points.return_value = cps
                code_text = cli.main(
                    ["map", "--lat", "47.1662", "--lon", "8.5155", "--format", "text"]
                )
            self.assertEqual(code_text, 0)
            self.assertIn("Hidden Wallbox 1 | INTERNAL | Available", text_out.getvalue())

            json_out = io.StringIO()
            with (
                contextlib.chdir(tmpdir),
                patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
                contextlib.redirect_stdout(json_out),
            ):
                instance = mock_cls.return_value.__enter__.return_value
                instance.session_token = None
                instance.refresh_token = None
                instance.anon_session_token = "anon-sess"
                instance.anon_refresh_token = "anon-ref"
                instance.get_charging_points.return_value = cps
                code_json = cli.main(["--json", "map", "--lat", "47.1662", "--lon", "8.5155"])
            self.assertEqual(code_json, 0)
            parsed = json.loads(json_out.getvalue())
            self.assertEqual(parsed[0]["id"], "cp-1")
            self.assertEqual(parsed[0]["latitude"], 47.1661)

            pub_out = io.StringIO()
            with (
                contextlib.chdir(tmpdir),
                patch("pyreadyhome.cli.ReadyHomeClient") as mock_cls,
                contextlib.redirect_stdout(pub_out),
            ):
                instance = mock_cls.return_value.__enter__.return_value
                instance.session_token = None
                instance.refresh_token = None
                instance.anon_session_token = "anon-sess"
                instance.anon_refresh_token = "anon-ref"
                instance.get_charging_points.return_value = []
                code_pub = cli.main(
                    ["map", "--lat", "47.1662", "--lon", "8.5155", "--public-only", "--format", "text"]
                )
            self.assertEqual(code_pub, 0)
            instance.get_charging_points.assert_called_once_with(
                47.1662,
                8.5155,
                5000.0,
                limit=200,
                offset=0,
                ignore_marketing_configuration=False,
                hidden_only=False,
                fetch_all=False,
            )

            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as ctx_err:
                cli.main(["map", "--lat", "47.1662", "--lon", "8.5155", "--hidden-only", "--public-only"])
            self.assertEqual(ctx_err.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
