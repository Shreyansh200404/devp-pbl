```groovy
pipeline {
    agent any

    environment {
        DOCKERHUB_USER = 'shreyansh200404'
        IMAGE_TAG = "${BUILD_NUMBER}"
        KUBECONFIG = '/var/lib/jenkins/.kube/config'
        K8S_NAMESPACE = 'automated-platform'
    }

    stages {

        stage('Git Checkout') {
            steps {
                checkout scm
                sh 'git branch --show-current'
            }
        }

        stage('Validate Environment') {
            steps {
                sh '''
                    set -eu
                    docker --version
                    kubectl version --client
                    kubectl get nodes
                    kubectl get namespace "$K8S_NAMESPACE"
                '''
            }
        }

        stage('Python Validation') {
            steps {
                sh '''
                    set -eu
                    python3 -m compileall -q services ops
                    echo "Python validation successful"
                '''
            }
        }

        stage('Build Docker Images') {
            steps {
                sh '''
                    set -eu

                    docker build \
                      -t "$DOCKERHUB_USER/project12-service:$IMAGE_TAG" \
                      -f services/Dockerfile ./services

                    docker build \
                      -t "$DOCKERHUB_USER/project12-gateway:$IMAGE_TAG" \
                      -f api-gateway/Dockerfile .

                    docker build \
                      -t "$DOCKERHUB_USER/project12-ops:$IMAGE_TAG" \
                      -f ops/Dockerfile .
                '''
            }
        }

        stage('Push Images to Docker Hub') {
            steps {
                withCredentials([
                    usernamePassword(
                        credentialsId: 'dockerhub-credentials',
                        usernameVariable: 'DOCKER_USER',
                        passwordVariable: 'DOCKER_PASSWORD'
                    )
                ]) {
                    sh '''
                        set -eu
                        set +x

                        echo "$DOCKER_PASSWORD" | docker login \
                          --username "$DOCKER_USER" \
                          --password-stdin

                        docker push "$DOCKERHUB_USER/project12-service:$IMAGE_TAG"
                        docker push "$DOCKERHUB_USER/project12-gateway:$IMAGE_TAG"
                        docker push "$DOCKERHUB_USER/project12-ops:$IMAGE_TAG"

                        docker logout
                    '''
                }
            }
        }

        stage('Deploy to Kubernetes') {
            steps {
                sh '''
                    set -eu

                    deploy_service() {
                        DEPLOYMENT="$1"
                        CONTAINER="$2"
                        IMAGE="$3"

                        echo "Deploying $DEPLOYMENT..."

                        kubectl set image \
                          deployment/"$DEPLOYMENT" \
                          "$CONTAINER=$IMAGE" \
                          -n "$K8S_NAMESPACE"

                        kubectl rollout status \
                          deployment/"$DEPLOYMENT" \
                          -n "$K8S_NAMESPACE" \
                          --timeout=300s
                    }

                    deploy_service auth auth \
                      "$DOCKERHUB_USER/project12-service:$IMAGE_TAG"

                    deploy_service products products \
                      "$DOCKERHUB_USER/project12-service:$IMAGE_TAG"

                    deploy_service orders orders \
                      "$DOCKERHUB_USER/project12-service:$IMAGE_TAG"

                    deploy_service payments payments \
                      "$DOCKERHUB_USER/project12-service:$IMAGE_TAG"

                    deploy_service notifications notifications \
                      "$DOCKERHUB_USER/project12-service:$IMAGE_TAG"

                    deploy_service ops ops \
                      "$DOCKERHUB_USER/project12-ops:$IMAGE_TAG"

                    deploy_service gateway gateway \
                      "$DOCKERHUB_USER/project12-gateway:$IMAGE_TAG"
                '''
            }
        }

        stage('Verify Deployment') {
            steps {
                sh '''
                    set -eu

                    echo "Checking Kubernetes deployments..."

                    kubectl get deployments -n "$K8S_NAMESPACE"

                    echo "Checking Kubernetes pods..."

                    kubectl get pods -n "$K8S_NAMESPACE"

                    echo "Checking services..."

                    kubectl get services -n "$K8S_NAMESPACE"
                '''
            }
        }
    }

    post {
        success {
            echo 'SUCCESS: Docker images built, pushed and deployed to Kubernetes.'
        }

        failure {
            echo 'FAILED: Check Jenkins Console Output and Kubernetes pod events.'
        }

        always {
            echo 'CI/CD pipeline execution completed.'
        }
    }
}
```