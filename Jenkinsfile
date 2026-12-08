pipeline {
    agent {
        label 'shopsphere-ci'
    }

    options {
        skipDefaultCheckout(true)
        timestamps()
        disableConcurrentBuilds()
        timeout(time: 45, unit: 'MINUTES')
        buildDiscarder(
            logRotator(
                numToKeepStr: '20',
                artifactNumToKeepStr: '10'
            )
        )
    }

    environment {
        DOCKER_HOST = 'unix:///run/user/1006/docker.sock'
        XDG_RUNTIME_DIR = '/run/user/1006'

        CI_DOCKER = '/opt/shopsphere-ci/bin/docker'
        CI_DB_ENV_FILE = '/home/shopsphere-ci/.config/shopsphere/test.env'

        CI_IMAGE = "shopsphere-api:ci-${BUILD_NUMBER}"
        CI_CONTAINER = "shopsphere-ci-${BUILD_NUMBER}"
        CI_ARTIFACT_DIR = "artifacts/ci-build-${BUILD_NUMBER}"
    }

    stages {

        stage('Checkout') {
            steps {
                checkout scm

                echo 'ShopSphere source checkout completed.'
            }
        }

        stage('Validate') {
            steps {
                sh(label: 'Validate source and CI configuration', script: '''
                    #!/usr/bin/env bash
                    set -Eeuo pipefail

                    mkdir -p "$CI_ARTIFACT_DIR"

                    echo "========== ROOTLESS DOCKER =========="
                    "$CI_DOCKER" version

                    echo
                    echo "========== SOURCE REVISION =========="
                    git rev-parse HEAD | tee "$CI_ARTIFACT_DIR/source-commit.txt"

                    echo
                    echo "========== GIT WHITESPACE VALIDATION =========="
                    git diff --check

                    echo
                    echo "========== PYTHON SYNTAX VALIDATION =========="

                    python3 - <<'PY'
import ast
from pathlib import Path

files = (
    sorted(Path("app").rglob("*.py"))
    + sorted(Path("tests").rglob("*.py"))
)

if not files:
    raise SystemExit("No Python source files found.")

for path in files:
    ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    print(f"PASS: {path}")

print(f"Validated {len(files)} Python files.")
PY

                    echo
                    echo "========== TEST DATABASE ENVIRONMENT =========="

                    if [ ! -r "$CI_DB_ENV_FILE" ]; then
                        echo "ERROR: CI database environment file is not readable."
                        exit 1
                    fi

                    if [ "$(stat -c '%U' "$CI_DB_ENV_FILE")" != "shopsphere-ci" ]; then
                        echo "ERROR: Unexpected CI environment file owner."
                        exit 1
                    fi

                    if [ "$(stat -c '%a' "$CI_DB_ENV_FILE")" != "600" ]; then
                        echo "ERROR: CI environment file must have mode 600."
                        exit 1
                    fi

                    if ! grep -qx 'DB_NAME=shopsphere_test' "$CI_DB_ENV_FILE"; then
                        echo "ERROR: CI database must be shopsphere_test."
                        exit 1
                    fi

                    for key in DB_HOST DB_PORT DB_NAME DB_USER DB_PASSWORD; do
                        if ! grep -Eq "^${key}=.+" "$CI_DB_ENV_FILE"; then
                            echo "ERROR: Required database variable is missing: $key"
                            exit 1
                        fi
                    done

                    echo "PASS: CI database configuration is present and protected."
                    echo "PASS: Test database target is shopsphere_test."

                    echo
                    echo "========== REQUIRED PROJECT FILES =========="

                    for file in \
                        app/Dockerfile \
                        app/main.py \
                        app/db.py \
                        app/requirements.txt \
                        tests/test_api.py \
                        tests/test_checkout.py
                    do
                        test -s "$file"
                        echo "PASS: $file"
                    done
                ''')
            }
        }

        stage('Build ShopSphere CI Image') {
            steps {
                sh(label: 'Build rootless ShopSphere image', script: '''
                    #!/usr/bin/env bash
                    set -Eeuo pipefail

                    echo "========== BUILD SHOPSPHERE IMAGE =========="

                    SOURCE_COMMIT="$(git rev-parse HEAD)"

                    "$CI_DOCKER" build \
                        --tag "$CI_IMAGE" \
                        --label "org.opencontainers.image.title=ShopSphere" \
                        --label "org.opencontainers.image.revision=$SOURCE_COMMIT" \
                        ./app

                    echo
                    echo "========== BUILT IMAGE ID =========="

                    "$CI_DOCKER" image inspect \
                        --format '{{.Id}}' \
                        "$CI_IMAGE" \
                        | tee "$CI_ARTIFACT_DIR/image-id.txt"
                ''')
            }
        }

        stage('Start Isolated CI Environment') {
            steps {
                sh(label: 'Start temporary CI container', script: '''
                    #!/usr/bin/env bash
                    set -Eeuo pipefail

                    echo "========== START CI CONTAINER =========="

                    "$CI_DOCKER" run \
                        --detach \
                        --name "$CI_CONTAINER" \
                        --env-file "$CI_DB_ENV_FILE" \
                        --mount "type=bind,src=${WORKSPACE}/tests,dst=/tests,readonly" \
                        "$CI_IMAGE"

                    echo
                    echo "========== WAIT FOR APPLICATION READINESS =========="

                    ready=0

                    for attempt in $(seq 1 60); do
                        if "$CI_DOCKER" exec "$CI_CONTAINER" \
                            python -c \
                            'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8000/ready", timeout=3)' \
                            >/dev/null 2>&1
                        then
                            ready=1
                            echo "PASS: ShopSphere API and database are ready."
                            break
                        fi

                        echo "Waiting for readiness ($attempt/60)..."
                        sleep 2
                    done

                    if [ "$ready" -ne 1 ]; then
                        echo "ERROR: ShopSphere did not become ready."
                        "$CI_DOCKER" logs --tail 100 "$CI_CONTAINER" || true
                        exit 1
                    fi
                ''')
            }
        }

        stage('Run API and Checkout Tests') {
            steps {
                sh(label: 'Run complete ShopSphere test suite', script: '''
                    #!/usr/bin/env bash
                    set -Eeuo pipefail

                    echo "========== RUN SHOPSPHERE AUTOMATED TESTS =========="

                    "$CI_DOCKER" exec \
                        -e SHOPSPHERE_TEST_URL=http://127.0.0.1:8000 \
                        "$CI_CONTAINER" \
                        python -m unittest discover \
                            -s /tests \
                            -p 'test_*.py' \
                            -v \
                        2>&1 | tee "$CI_ARTIFACT_DIR/test-output.log"

                    echo
                    echo "PASS: Complete ShopSphere test suite passed."
                ''')
            }
        }

        stage('Archive Tested Image') {
            steps {
                sh(label: 'Save tested Docker image', script: '''
                    #!/usr/bin/env bash
                    set -Eeuo pipefail

                    echo "========== ARCHIVE TESTED IMAGE =========="

                    "$CI_DOCKER" save \
                        --output "$CI_ARTIFACT_DIR/shopsphere-api-ci-${BUILD_NUMBER}.tar" \
                        "$CI_IMAGE"

                    echo
                    echo "========== IMAGE ARCHIVE DETAILS =========="

                    ls -lh "$CI_ARTIFACT_DIR/shopsphere-api-ci-${BUILD_NUMBER}.tar"
                ''')
            }
        }
    }

    post {
        always {
            script {
                sh(label: 'Collect logs and clean CI resources', script: '''
                    #!/usr/bin/env bash
                    set +e

                    mkdir -p "$CI_ARTIFACT_DIR"

                    touch \
                        "$CI_ARTIFACT_DIR/test-output.log" \
                        "$CI_ARTIFACT_DIR/container.log"

                    echo "========== COLLECT CI CONTAINER LOGS =========="

                    if "$CI_DOCKER" container inspect "$CI_CONTAINER" \
                        >/dev/null 2>&1
                    then
                        "$CI_DOCKER" logs "$CI_CONTAINER" \
                            > "$CI_ARTIFACT_DIR/container.log" 2>&1

                        echo "Container logs collected."
                    else
                        echo "No CI container was created."
                    fi

                    echo
                    echo "========== CLEAN UP CI CONTAINER =========="

                    "$CI_DOCKER" rm -f "$CI_CONTAINER" \
                        >/dev/null 2>&1 || true

                    echo "Temporary CI container cleanup attempted."

                    echo
                    echo "========== REMOVE LOCAL CI IMAGE =========="

                    "$CI_DOCKER" image rm "$CI_IMAGE" \
                        >/dev/null 2>&1 || true

                    echo "Local CI image cleanup attempted."
                ''')

                archiveArtifacts(
                    artifacts: "${env.CI_ARTIFACT_DIR}/**",
                    allowEmptyArchive: true,
                    fingerprint: true
                )
            }
        }
    }
}
