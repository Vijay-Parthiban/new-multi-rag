"""Keep legacy unit tests on the pre-Keycloak open test configuration."""
import os

os.environ["KEYCLOAK_ENABLED"] = "false"
os.environ["API_KEY"] = ""
