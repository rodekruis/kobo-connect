# kobo-connect

Connect Kobo to anything, including itself.

Built to support Red Cross Red Crescent National Societies.

## Description

Synopsis: a [dockerized](https://www.docker.com/) [python](https://www.python.org/) API that sends Kobo submissions and their attachments to other API-enabled applications, changing field names if necessary. It is basically an extension of the [KoboToolbox REST Services](https://support.kobotoolbox.org/rest_services.html).

Integrations:
* [Kobo](docs/Kobo.md)
* [EspoCRM](docs/EspoCRM.md)
* [121](docs/121.md)
* [Bitrix24](docs/Bitrix24.md)

API Specification: https://kobo-connect.azurewebsites.net/docs

If a submission lists attachments but their metadata is invalid or unavailable,
the forwarding endpoints return an error instead of sending incomplete data.

## Run locally

```
pip install uv
uv sync
uv run uvicorn main:app --reload
```

### AI Disclaimer

Parts of the code in this repository were written and reviewed with the assistance of AI tools, including large language models (LLMs). All AI-generated code has been reviewed by human contributors before being merged. The humans involved take responsibility for the correctness and quality of the code. If you have questions or concerns, please contact the maintainers.
