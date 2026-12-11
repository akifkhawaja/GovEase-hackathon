"""
Bilingual (English / Arabic), right-to-left aware chat interface for a
Future Vision hackathon agent. Participants point it at their deployed
AgentCore Runtime and sign in with Amazon Cognito.

Configuration comes from web_config.json (written by the commands on the
"Add a Web UI" page) or from environment variables:
    COGNITO_WEB_CLIENT_ID  public app client (no secret, USER_PASSWORD_AUTH)
    AGENT_RUNTIME_ARN      ARN of your deployed AgentCore Runtime

Security model:
- Sign-in is required. The app verifies the Cognito access token with
  GetUser before every agent call and fails closed if it is missing,
  expired, or the configuration is incomplete.
- The verified Cognito user id (sub) is sent as actor_id, so memory is
  scoped per user.
- The agent is called with your local AWS credentials (SigV4), so keep the
  app on your own machine: bind it to 127.0.0.1 as shown below.

Run locally:
    pip install streamlit boto3
    streamlit run app.py --server.address 127.0.0.1 --server.port 8501
"""

import json
import os
import uuid

import boto3
import streamlit as st

REGION = os.environ.get("AWS_REGION", "us-west-2")

STRINGS = {
    "en": {
        "title": "Future Vision Assistant",
        "welcome": "Hello. How can I help you today?",
        "input": "Type your message",
        "signin": "Sign in",
        "email": "Email",
        "password": "Password",
        "new_password": "Choose a new password",
        "set_password": "Set password",
        "logout": "Sign out",
        "config_missing": "The web interface is not configured. Create web_config.json as described on the Add a Web UI page.",
        "session_expired": "Your session has expired. Sign in again.",
    },
    "ar": {
        "title": "مساعد المستقبل",
        "welcome": "مرحبا. كيف يمكنني مساعدتك اليوم؟",
        "input": "اكتب رسالتك",
        "signin": "تسجيل الدخول",
        "email": "البريد الإلكتروني",
        "password": "كلمة المرور",
        "new_password": "اختر كلمة مرور جديدة",
        "set_password": "تعيين كلمة المرور",
        "logout": "تسجيل الخروج",
        "config_missing": "واجهة الويب غير مهيأة. أنشئ الملف web_config.json كما هو موضح في صفحة إضافة واجهة ويب.",
        "session_expired": "انتهت صلاحية الجلسة. سجّل الدخول مرة أخرى.",
    },
}


def load_config() -> dict:
    """Load the web client id and runtime ARN from web_config.json or the environment."""
    config = {}
    path = os.environ.get("WEB_CONFIG", "web_config.json")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as handle:
            config = json.load(handle)
    config["client_id"] = config.get("client_id") or os.environ.get("COGNITO_WEB_CLIENT_ID", "")
    config["runtime_arn"] = config.get("runtime_arn") or os.environ.get("AGENT_RUNTIME_ARN", "")
    return config


def apply_direction(lang: str) -> None:
    """Apply right-to-left layout for Arabic."""
    if lang == "ar":
        st.markdown(
            "<style>.stApp { direction: rtl; text-align: right; }</style>",
            unsafe_allow_html=True,
        )


def cognito():
    return boto3.client("cognito-idp", region_name=REGION)


def verified_user(access_token: str):
    """Return the Cognito user id (sub) for a valid access token, or None.

    GetUser is validated by Cognito itself, so an expired, revoked, or forged
    token is rejected here rather than trusted.
    """
    if not access_token:
        return None
    try:
        user = cognito().get_user(AccessToken=access_token)
    except Exception:  # noqa: BLE001 - any failure means "not signed in"
        return None
    attributes = {a["Name"]: a["Value"] for a in user.get("UserAttributes", [])}
    return attributes.get("sub")


def finish_sign_in(result: dict) -> bool:
    """Store the tokens only after Cognito has verified them."""
    access_token = (result or {}).get("AccessToken")
    sub = verified_user(access_token)
    if not sub:
        return False
    st.session_state["access_token"] = access_token
    st.session_state["actor_id"] = sub
    st.session_state["session_id"] = str(uuid.uuid4())
    st.session_state.pop("challenge", None)
    return True


def sign_in(config: dict, email: str, password: str) -> bool:
    try:
        resp = cognito().initiate_auth(
            ClientId=config["client_id"],
            AuthFlow="USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": email, "PASSWORD": password},
        )
    except Exception as exc:  # noqa: BLE001
        st.error(str(exc))
        return False
    if resp.get("ChallengeName") == "NEW_PASSWORD_REQUIRED":
        st.session_state["challenge"] = {"session": resp["Session"], "username": email}
        return False
    return finish_sign_in(resp.get("AuthenticationResult"))


def complete_new_password(config: dict, new_password: str) -> bool:
    challenge = st.session_state.get("challenge", {})
    try:
        resp = cognito().respond_to_auth_challenge(
            ClientId=config["client_id"],
            ChallengeName="NEW_PASSWORD_REQUIRED",
            Session=challenge.get("session", ""),
            ChallengeResponses={
                "USERNAME": challenge.get("username", ""),
                "NEW_PASSWORD": new_password,
            },
        )
    except Exception as exc:  # noqa: BLE001
        st.error(str(exc))
        return False
    return finish_sign_in(resp.get("AuthenticationResult"))


def invoke_agent(config: dict, prompt: str) -> str:
    """Invoke the deployed AgentCore Runtime with the verified user's identity."""
    client = boto3.client("bedrock-agentcore", region_name=REGION)
    payload = json.dumps({
        "prompt": prompt,
        "language": st.session_state.get("lang", "en"),
        "actor_id": st.session_state["actor_id"],
        "session_id": st.session_state["session_id"],
    }).encode("utf-8")
    resp = client.invoke_agent_runtime(
        agentRuntimeArn=config["runtime_arn"],
        runtimeSessionId=st.session_state["session_id"],
        payload=payload,
    )
    body = resp["response"].read().decode("utf-8")
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return body


def sign_in_form(config: dict, text: dict) -> None:
    st.subheader(text["signin"])
    if "challenge" in st.session_state:
        new_password = st.text_input(text["new_password"], type="password")
        if st.button(text["set_password"]) and new_password:
            if complete_new_password(config, new_password):
                st.rerun()
        return
    email = st.text_input(text["email"])
    password = st.text_input(text["password"], type="password")
    if st.button(text["signin"]) and email and password:
        if sign_in(config, email, password) or "challenge" in st.session_state:
            st.rerun()


def main() -> None:
    config = load_config()
    lang = st.sidebar.selectbox("Language / اللغة", ["en", "ar"], index=0)
    st.session_state["lang"] = lang
    apply_direction(lang)
    text = STRINGS[lang]

    st.title(text["title"])

    # Fail closed: without a configured client and runtime, nothing is reachable.
    if not config["client_id"] or not config["runtime_arn"]:
        st.error(text["config_missing"])
        return

    if not st.session_state.get("access_token"):
        sign_in_form(config, text)
        return

    if st.sidebar.button(text["logout"]):
        st.session_state.clear()
        st.rerun()

    if "history" not in st.session_state:
        st.session_state["history"] = [("assistant", text["welcome"])]

    for role, message in st.session_state["history"]:
        with st.chat_message(role):
            st.write(message)

    prompt = st.chat_input(text["input"])
    if prompt:
        # Re-verify the token on every call, so an expired session cannot reach the agent.
        if verified_user(st.session_state.get("access_token")) != st.session_state.get("actor_id"):
            st.session_state.clear()
            st.warning(text["session_expired"])
            return
        st.session_state["history"].append(("user", prompt))
        with st.chat_message("user"):
            st.write(prompt)
        reply = invoke_agent(config, prompt)
        st.session_state["history"].append(("assistant", reply))
        with st.chat_message("assistant"):
            st.write(reply)


if __name__ == "__main__":
    main()
