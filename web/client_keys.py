"""Run offline on the customer side. Send only the registration code to the team."""
from hashlib import sha256
from secrets import token_urlsafe

if __name__ == "__main__":
    phone, ops = token_urlsafe(32), token_urlsafe(32)
    print("請將以下兩組金鑰分開保管，請勿交給製作團隊。")
    print("App 1 量測金鑰", phone)
    print("App 2 維運金鑰", ops)
    print("僅將下方一行註冊碼提供給製作團隊")
    print(".".join(sha256(key.encode()).hexdigest() for key in (phone, ops)))
