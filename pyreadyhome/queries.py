"""GraphQL queries and mutations extracted from readyhome+ v3.5.0."""

from __future__ import annotations

from collections.abc import Sequence

BASE_CONNECTOR_FRAGMENT = (
    "fragment BaseConnector on Connector { id label evseId status { simple } "
    "connectorType { id label chargePointType maxPowerRating plugType standard } sortOrder }"
)

BASE_CHARGING_POINT_FRAGMENT = (
    "fragment BaseChargingPoint on Cp { id label publicName latitude longitude address zip city country "
    "status { simple } connectors { __typename ...BaseConnector } siteId isFavoured "
    "displayAttributes { mode } information { marketingDisplay } accessType }"
)


def build_batch_connectors_query(targets: Sequence[tuple[str, str]]) -> str:
    """Build a single aliased GraphQL query for multiple connectors.

    Each entry in `targets` is `(alias, kind)` where `kind` is `"evse_id"` or `"id"`.
    """
    if not targets:
        raise ValueError("targets must not be empty")

    var_defs: list[str] = []
    selections: list[str] = []
    has_evse = False
    for alias, kind in targets:
        if kind == "evse_id":
            has_evse = True
            var_defs.append(f"${alias}: String!")
            selections.append(
                f"{alias}: connectorByEvseId(evseId: ${alias}, ignoreMarketingConfiguration: true) "
                "{ __typename ...BaseConnector cp { __typename ...BaseChargingPoint } }"
            )
        elif kind == "id":
            var_defs.append(f"${alias}: ID!")
            selections.append(
                f"{alias}: connector(id: ${alias}, ignoreMarketingConfiguration: true) "
                "{ __typename ...BaseConnector }"
            )
        else:
            raise ValueError(f"Unsupported connector target kind: {kind}")

    fragments = [BASE_CONNECTOR_FRAGMENT]
    if has_evse:
        fragments.append(BASE_CHARGING_POINT_FRAGMENT)

    return (
        f"query batchConnectors({', '.join(var_defs)}) {{ {' '.join(selections)} }}  "
        + "  ".join(fragments)
    )

INIT_SESSION = (
    "mutation initSession($username: String!, $password: String!) { "
    "initSession(username: $username, password: $password) { "
    "__typename ...SessionResponse } }  "
    "fragment SessionResponse on SessionAuthenticationResponse { sessionToken refreshToken }"
)

INIT_ANONYMOUS_SESSION = (
    "mutation initAnonymousSession { initAnonymousSession { __typename ...SessionResponse } }  "
    "fragment SessionResponse on SessionAuthenticationResponse { sessionToken refreshToken }"
)

RENEW_SESSION = (
    "mutation renewSession { renewSession { __typename ...SessionResponse } }  "
    "fragment SessionResponse on SessionAuthenticationResponse { sessionToken refreshToken }"
)

USERDATA = (
    "query userdata { contact { __typename ...BaseContact } }  "
    "fragment BaseContact on Contact { id isCompany firstName name vat phone mobile email "
    "language gender birthday createdAt updatedAt termsAndConditionsAccepted "
    "legalDocumentsAccepted { legalDocumentAccepted legalDocumentType } isDeactivated "
    "address { street zip city state country } currency { isoCode } isDeactivated }"
)

CONNECTOR_FOR_EVSEID = (
    "query connectorForEvseid($evseId: String!) { "
    "connectorByEvseId(evseId: $evseId, ignoreMarketingConfiguration: true) { "
    "__typename ...BaseConnector cp { __typename ...BaseChargingPoint } } }  "
    "fragment BaseConnector on Connector { id label evseId status { simple } "
    "connectorType { id label chargePointType maxPowerRating plugType standard } sortOrder }  "
    "fragment BaseChargingPoint on Cp { id label publicName latitude longitude address zip city country "
    "status { simple } connectors { __typename ...BaseConnector } siteId isFavoured "
    "displayAttributes { mode } information { marketingDisplay } accessType }"
)

CONNECTOR_BY_ID = (
    "query connectorById($conId: ID!) { "
    "connector(id: $conId, ignoreMarketingConfiguration: true) { __typename ...BaseConnector } }  "
    "fragment BaseConnector on Connector { id label evseId status { simple } "
    "connectorType { id label chargePointType maxPowerRating plugType standard } sortOrder }"
)

CP_BY_ID = (
    "query cpById($cpId: ID!) { "
    "cp(id: $cpId, ignoreMarketingConfiguration: true) { "
    "__typename ...BaseChargingPoint ...DetailChargingPoint } }  "
    "fragment BaseConnector on Connector { id label evseId status { simple } "
    "connectorType { id label chargePointType maxPowerRating plugType standard } sortOrder }  "
    "fragment BaseChargingPoint on Cp { id label publicName latitude longitude address zip city country "
    "status { simple } connectors { __typename ...BaseConnector } siteId isFavoured "
    "displayAttributes { mode } information { marketingDisplay } accessType }  "
    "fragment DetailChargingPoint on Cp { id address city zip country isFavoured "
    "information { openingTimes { description regularHours { weekday operatingHours { begin end } } "
    "exceptionalOpenings { begin end } exceptionalClosings { begin end } } payment additional marketingDisplay } "
    "contact { phone email } images { url } connectors { __typename ...BaseConnector } }"
)

CP_CAPABILITIES = (
    "query cpCapabilities($id: String!) { cpCapabilities(id: $id) { hasRemoteCommands } }"
)

AVAILABLE_CARDS_FOR_CHARGING = (
    "query availableCardsForCharging($connectorId: String!) { "
    "availableCardsForChargingProcess(connectorId: $connectorId) { "
    "__typename ...CardForCharging } }  "
    "fragment BaseCardInterface on CardInterface { "
    "id tagId number label expiryDate preauthRequired type }  "
    "fragment CurrencyAmountDetails on CurrencyAmount { amount currency { isoCode } }  "
    "fragment ChargingRate on RateDescriptionForChargingProcess { "
    "shortDescription description "
    "preauthAmount: preauthCurrencyAmount { __typename ...CurrencyAmountDetails } "
    "availablePreauthAmounts: preauthCurrencyAmounts { __typename ...CurrencyAmountDetails } }  "
    "fragment CardForCharging on CardForChargingProcess { "
    "__typename ...BaseCardInterface rate { __typename ...ChargingRate } }"
)

LOAD_CARDS = (
    "query loadCards { cardsPaged { data { __typename ...BaseCard } } }  "
    "fragment BaseCardInterface on CardInterface { "
    "id tagId number label expiryDate preauthRequired type }  "
    "fragment CurrencyAmountDetails on CurrencyAmount { amount currency { isoCode } }  "
    "fragment BaseRateOption on RateOption { "
    "id name description shortDescription "
    "preauthAmount: preauthCurrencyAmount { __typename ...CurrencyAmountDetails } "
    "availablePreauthAmounts: preauthCurrencyAmounts { __typename ...CurrencyAmountDetails } }  "
    "fragment BaseCard on Card { __typename ...BaseCardInterface status "
    "rate { __typename ...BaseRateOption } deactivationReason }"
)

CHARGE_LOGS = (
    "query chargeLogs($pagination: PaginationFilter, $type: ChargeLogType, $filter: ChargelogFilter) { "
    "chargelogsPaged(pagination: $pagination, type: $type, filters: $filter) { "
    "pagination { __typename ...Page } data { __typename ...BaseChargeLog } } }  "
    "fragment Page on Pagination { isLastPage offset totalCount limit }  "
    "fragment BaseConnector on Connector { id label evseId status { simple } "
    "connectorType { id label chargePointType maxPowerRating plugType standard } sortOrder }  "
    "fragment BaseChargeLog on Chargelog { id status connector { __typename ...BaseConnector "
    "cp { id label publicName address city zip country contact { phone email } accessType } } "
    "dateStart dateEnd energyConsumption sessionId cost { grossAmount currency } }"
)

CHARGE_LOG_BY_ID = (
    "query chargeLogByID($id: ID!) { chargelog(id: $id) { __typename ...BaseChargeLog } }  "
    "fragment BaseConnector on Connector { id label evseId status { simple } "
    "connectorType { id label chargePointType maxPowerRating plugType standard } sortOrder }  "
    "fragment BaseChargeLog on Chargelog { id status connector { __typename ...BaseConnector "
    "cp { id label publicName address city zip country contact { phone email } accessType } } "
    "dateStart dateEnd energyConsumption sessionId cost { grossAmount currency } }"
)

ATTEMPT_START_CHARGING = (
    "mutation attemptStartCharging($input: AttemptRemoteStartInput!) { "
    "attemptRemoteStart(input: $input) { __typename ...BaseAttemptRemoteStartResponse } }  "
    "fragment BaseAttemptRemoteStartResponse on AttemptRemoteStartResponse { "
    "chargeLogId connectorId failureReason id isFailure lastSentAt status }"
)

ATTEMPT_START_CHARGING_STATUS = (
    "query attemptStartChargingStatus($id: String!) { "
    "remoteStartAttemptStatus(id: $id) { __typename ...BaseAttemptRemoteStartResponse } }  "
    "fragment BaseAttemptRemoteStartResponse on AttemptRemoteStartResponse { "
    "chargeLogId connectorId failureReason id isFailure lastSentAt status }"
)

START_CHARGING = (
    "mutation startCharging($auth: Authorization, $connector: String) { "
    "remoteStart(authorization: $auth, connector: $connector) { "
    "__typename ...BaseRemoteStartResponse } }  "
    "fragment BaseRemoteStartResponse on RemoteStartResponse { "
    "code id message session status transaction }"
)

STOP_CHARGING = (
    "mutation stopCharging($transactionID: String) { "
    "remoteStop(transaction: $transactionID) { status message code title } }"
)

PAGE_FRAGMENT = "fragment Page on Pagination { isLastPage offset totalCount limit }"

CPS_PAGED_LOCATION_BASED = (
    "query cpsPagedLocationBased("
    "$pagination: PaginationFilter, "
    "$location: LocationFilter, "
    "$ignoreMarketing: Boolean"
    ") { "
    "cpsPagedLocationBased("
    "pagination: $pagination, "
    "location: $location, "
    "ignoreMarketingConfiguration: $ignoreMarketing"
    ") { "
    "pagination { __typename ...Page } "
    "data { __typename ...BaseChargingPoint } "
    "} }  "
    f"{PAGE_FRAGMENT}  "
    f"{BASE_CONNECTOR_FRAGMENT}  "
    f"{BASE_CHARGING_POINT_FRAGMENT}"
)
