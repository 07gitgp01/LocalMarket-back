"""Orange Money Burkina Faso — paiement marchand par OTP.

Flux :
1. le client compose `*144*4*6*<montant>#` sur son téléphone et reçoit un OTP ;
2. il saisit cet OTP chez nous ;
3. nous appelons l'API marchande avec numéro + montant + OTP : la réponse est
   immédiate (succès ou refus), pas de webhook.

L'API marchande OM BF échange des messages XML (`<COMMAND><TYPE>OMPREQ</TYPE>…`)
avec des identifiants fournis au contrat. Les noms de balises ci-dessous sont
ceux de la version publique de l'API ; **à valider avec la documentation
remise par Orange à la signature** (ils sont isolés dans `build_request` et
`parse_response`, seuls endroits à adapter).
"""

import xml.etree.ElementTree as ET  # noqa: N817
from xml.sax.saxutils import escape

import httpx

from app.modules.payments.providers.base import MethodInfo, ProviderError, ProviderResult, local_msisdn


class OrangeMoneyBFProvider:
    def __init__(
        self,
        info: MethodInfo,
        *,
        api_url: str,
        merchant_msisdn: str,
        api_username: str,
        api_password: str,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.info = info
        self.api_url = api_url
        self.merchant_msisdn = merchant_msisdn
        self.api_username = api_username
        self.api_password = api_password
        self._http = http

    async def initiate(
        self, *, reference: str, amount: int, phone_number: str | None, order_id: int | None = None
    ) -> ProviderResult:
        if not phone_number:
            raise ProviderError("Numéro Orange Money requis")
        # Aucun appel à ce stade : l'OTP est généré par le client via USSD.
        return ProviderResult(
            "awaiting_confirmation",
            requires_otp=True,
            instructions=f"Composez *144*4*6*{amount}# pour obtenir votre code de paiement, puis saisissez-le.",
        )

    async def confirm(
        self, *, reference: str, amount: int, phone_number: str | None, otp: str | None, **_
    ) -> ProviderResult:
        if not otp or not phone_number:
            return ProviderResult("failed", failure_reason="Code de paiement requis")
        payload = self.build_request(reference=reference, amount=amount, customer=local_msisdn(phone_number), otp=otp)
        client = self._http or httpx.AsyncClient(timeout=30)
        try:
            response = await client.post(self.api_url, content=payload, headers={"Content-Type": "application/xml"})
        except httpx.HTTPError as exc:
            raise ProviderError("Orange Money est momentanément injoignable, réessayez") from exc
        finally:
            if self._http is None:
                await client.aclose()
        return self.parse_response(response.text)

    # --- Format d'échange (seuls endroits à ajuster selon la doc Orange) ------
    def build_request(self, *, reference: str, amount: int, customer: str, otp: str) -> str:
        fields = {
            "TYPE": "OMPREQ",
            "customer_msisdn": customer,
            "merchant_msisdn": self.merchant_msisdn,
            "api_username": self.api_username,
            "api_password": self.api_password,
            "amount": str(amount),
            "PROVIDER": "101",
            "PROVIDER2": "101",
            "PAYID": "12",
            "PAYID2": "12",
            "otp": otp,
            "reference_number": reference,
            "ext_txn_id": reference,
        }
        body = "".join(f"<{k}>{escape(v)}</{k}>" for k, v in fields.items())
        return f"<?xml version='1.0' encoding='UTF-8'?><COMMAND>{body}</COMMAND>"

    @staticmethod
    def parse_response(text: str) -> ProviderResult:
        try:
            # La réponse n'a pas toujours d'élément racine unique : on l'enveloppe.
            root = ET.fromstring(f"<r>{text.split('?>', 1)[-1]}</r>")  # noqa: S314 - réponse d'un tiers de confiance
        except ET.ParseError as exc:
            raise ProviderError("Réponse Orange Money illisible") from exc
        status = (root.findtext(".//status") or "").strip()
        message = (root.findtext(".//message") or "").strip()
        transaction = (root.findtext(".//transID") or "").strip() or None
        if status == "200":
            return ProviderResult("succeeded", transaction)
        return ProviderResult("failed", transaction, failure_reason=message or f"Refus Orange Money ({status})")
