project           = "veritas-prod"
api_min_instances = 1
# Not optional, and not covered by any gate: `terraform validate` takes no
# -var-file, so nothing reads this file until the apply that uses it. false is
# the variables.tf default and G0.10 removed Firestore, so a prod apply without
# this line leaves db.py's store() with no backend at all — every /v1 request
# 500s while /health still answers.
sql_store = true
# "" is the default, and monitoring.tf counts the notification channel off it:
# every alert policy would deploy wired to nobody.
alert_email = "ledgercross.team@gmail.com"
# PLACEHOLDER — must be this project's real journey hosting origin before any
# apply. It is the only origin the uploads bucket's CORS rule allows, so a
# wrong value means every applicant's signed PUT is blocked by the browser.
verify_origin = "https://verify.veritas.example"
