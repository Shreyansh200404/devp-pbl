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
            }
        }

        stage('Python Validation') {
            steps {
                sh '''
                    python3 -m compileall -q services ops
                    echo "Python validation successful"
                '''
            }
        }

        stage('Build Docker Images') {
            steps {
                sh '''
                    docker build \
                      -t $DOCKERHUB_USER/project12-service:$IMAGE_TAG \
                      -f services/Dockerfile ./services

                    docker build \
                      -t $DOCKERHUB_USER/project12-gateway:$IMAGE_TAG \
                      -f api-gateway/Dockerfile .

                    docker build \
                      -t $DOCKERHUB_USER/project12-ops:$IMAGE_TAG \
                      -f ops/Dockerfile .
                '''
            }
        }

        stage('Docker Hub Login and Push') {
            steps {
                withCredentials([
                    usernamePassword(
                        credentialsId: 'dockerhub-credentials',
                        usernameVariable: 'DOCKER_USER',
                        passwordVariable: 'DOCKER_PASSWORD'
                    )
                ]) {
                    sh '''
                        set +x
                        echo "$DOCKER_PASSWORD" | docker login \
                          -u "$DOCKER_USER" --password-stdin

                        docker push $DOCKERHUB_USER/project12-service:$IMAGE_TAG
                        docker push $DOCKERHUB_USER/project12-gateway:$IMAGE_TAG
                        docker push $DOCKERHUB_USER/project12-ops:$IMAGE_TAG

                        docker logout
                    '''
                }
            }
        }

        stage('Deploy to Kubernetes') {
            steps {
                sh '''
                    kubectl set image deployment/auth \
                      auth=$DOCKERHUB_USER/project12-service:$IMAGE_TAG \
                      -n $K8S_NAMESPACE

                    kubectl set image deployment/products \
                      products=$DOCKERHUB_USER/project12-service:$IMAGE_TAG \
                      -n $K8S_NAMESPACE

                    kubectl set image deployment/orders \
                      orders=$DOCKERHUB_USER/project12-service:$IMAGE_TAG \
                      -n $K8S_NAMESPACE

                    kubectl set image deployment/payments \
                      payments=$DOCKERHUB_USER/project12-service:$IMAGE_TAG \
                      -n $K8S_NAMESPACE

                    kubectl set image deployment/notifications \
                      notifications=$DOCKERHUB_USER/project12-service:$IMAGE_TAG \
                      -n $K8S_NAMESPACE

                    kubectl set image deployment/gateway \
                      gateway=$DOCKERHUB_USER/project12-gateway:$IMAGE_TAG \
                      -n $K8S_NAMESPACE

                    kubectl set image deployment/ops \
                      ops=$DOCKERHUB_USER/project12-ops:$IMAGE_TAG \
                      -n $K8S_NAMESPACE
                '''
            }
        }

        stage('Verify Deployment') {
            steps {
                sh '''
                    kubectl rollout status deployment/auth -n $K8S_NAMESPACE --timeout=180s
                    kubectl rollout status deployment/products -n $K8S_NAMESPACE --timeout=180s
                    kubectl rollout status deployment/orders -n $K8S_NAMESPACE --timeout=180s
                    kubectl rollout status deployment/payments -n $K8S_NAMESPACE --timeout=180s
                    kubectl rollout status deployment/notifications -n $K8S_NAMESPACE --timeout=180s
                    kubectl rollout status deployment/gateway -n $K8S_NAMESPACE --timeout=180s
                    kubectl rollout status deployment/ops -n $K8S_NAMESPACE --timeout=180s

                    kubectl get pods -n $K8S_NAMESPACE
                '''
            }
        }
    }

    post {
        success {
            echo 'CI/CD pipeline completed successfully!'
        }

        failure {
            echo 'Pipeline failed. Check Jenkins Console Output.'
        }
    }
}